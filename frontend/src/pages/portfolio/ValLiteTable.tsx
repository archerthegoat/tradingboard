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

type PricedInGapDisplay =
  | { kind: 'missing'; label: string; sub: null; tone: 'muted'; tooltip: string }
  | { kind: 'capex_distorted'; label: string; sub: string; tone: 'warn'; tooltip: string }
  | { kind: 'cycle_base_distorted'; label: string; sub: string | null; tone: 'warn'; tooltip: string }
  | { kind: 'normal'; label: string; sub: null; tone: 'pos' | 'warn' | 'neg'; tooltip: string }

function classifyPricedInGapDisplay(vl: ValLiteModel): PricedInGapDisplay {
  if (!isNum(vl.priced_in_gap_pct)) {
    return {
      kind: 'missing',
      label: '—',
      sub: null,
      tone: 'muted',
      tooltip: '缺少有效自由现金流或 3 年营收历史，暂不反推隐含增速',
    }
  }
  if (
    isNum(vl.owner_fcf_yield_pct) &&
    vl.owner_fcf_yield_pct < 1.5 &&
    isNum(vl.implied_growth_pct) &&
    vl.implied_growth_pct > 50
  ) {
    return {
      kind: 'capex_distorted',
      label: 'CapEx 失真',
      sub: `FCF仅 ${vl.owner_fcf_yield_pct.toFixed(1)}%`,
      tone: 'warn',
      tooltip: `当期扣股权激励自由现金流率仅 ${vl.owner_fcf_yield_pct.toFixed(2)}%（多受高资本开支压低），反向 DCF 隐含增速 ${vl.implied_growth_pct.toFixed(1)}% vs 3 年营收复合 ${fmtPct(vl.rev_cagr_3y_pct, 1)}（原差值 ${fmtSignedPp(vl.priced_in_gap_pct, 1)}），不建议据此直接判贵`,
    }
  }
  if (isNum(vl.rev_cagr_3y_pct) && Math.abs(vl.rev_cagr_3y_pct) > 50) {
    return {
      kind: 'cycle_base_distorted',
      label: '高周期基数',
      sub: isNum(vl.implied_growth_pct) ? `隐含 ${vl.implied_growth_pct.toFixed(0)}%` : null,
      tone: 'warn',
      tooltip: `近 3 年营收年化增速 ${vl.rev_cagr_3y_pct.toFixed(1)}% 处于强周期或爆发期极值，直接相减会放大差值（市场隐含增速 ${fmtPct(vl.implied_growth_pct, 1)}，原差值 ${fmtSignedPp(vl.priced_in_gap_pct, 1)}）；请直接看市场隐含增速本身`,
    }
  }
  return {
    kind: 'normal',
    label: fmtSignedPp(vl.priced_in_gap_pct, 1),
    sub: null,
    tone: vl.priced_in_gap_pct <= 0 ? 'pos' : vl.priced_in_gap_pct > 5 ? 'neg' : 'warn',
    tooltip: `市场隐含 5 年增速 ${fmtPct(vl.implied_growth_pct, 1)} − 过去 3 年营收复合 ${fmtPct(vl.rev_cagr_3y_pct, 1)} = ${fmtSignedPp(vl.priced_in_gap_pct, 1)}`,
  }
}

function resolveNaText(row: { kind: 'stock' | 'etf'; val_lite?: ValLiteModel | null }): string {
  const reason = row.val_lite?.na_reason?.trim()
  if (reason) return reason
  if (row.kind === 'etf') return 'ETF 不适用个股估值'
  if (!row.val_lite) return '待同步轻量估值快照'
  return '数据不足，暂不可估'
}

function resolveVerdictBadgeText(vl: ValLiteModel): string {
  if (vl.verdict === 'na') {
    if (vl.status !== 'ok') return '不适用'
    if (isNum(vl.primary_multiple) && !isNum(vl.primary_multiple_pct_5y)) return '暂缺分位'
    return '数据不足'
  }
  return vl.verdict_label_zh || '暂缺'
}

function buildRowDragModule(row: PortfolioWorkbenchRow): AiModuleContext {
  const vl = row.val_lite
  const raw: AiModuleContext = {
    moduleId: `val-lite:row:${row.symbol}`,
    kind: 'val_lite_row',
    title: `${row.symbol} 轻量估值体检`,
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
 * 7-Metric Cross-Watchlist Valuation Checkup Table for `/portfolio`.
 * - Wrapped in `<DraggableContextBlock>` + individual draggable ticker rows into DSH.
 * - Shows honest `na_reason` (`ETF` / `20-F ADR` / `财报超 210 天`) instead of blanks or fake zeros.
 * - Guards distorted reverse-DCF readings (`CapEx 失真` / `高周期基数`) while preserving raw values on hover.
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
      title="轻量估值体检表"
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
        <div className="flex flex-col gap-1.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-table font-semibold text-primary">轻量估值体检表</h2>
              <span className="text-muted">7 项核心指标 · 可拖入单行至 DSH 深聊</span>
            </div>
            <div className="flex flex-wrap items-center gap-2 font-mono tabular-nums">
              <StatusBadge tone="pos">便宜 {counts.cheap}</StatusBadge>
              <StatusBadge tone="info">合理 {counts.fair}</StatusBadge>
              <StatusBadge tone="warn">分歧 {counts.mixed}</StatusBadge>
              <StatusBadge tone="neg">偏贵 {counts.rich}</StatusBadge>
              <StatusBadge tone="neutral">暂缺 {counts.na}</StatusBadge>
            </div>
          </div>
          <p className="pt-0.5 pb-1 text-xs text-muted">
            看懂顺序：① 5年历史分位（越低越便宜）→ ② 平滑盈利收益率是否跑赢美债/标普 → ③ 自由现金流与排雷红旗
          </p>
        </div>

        <div className="tb-porcelain w-full overflow-x-auto">
          <table aria-label="轻量估值体检表" className="w-full border-collapse text-xs tabular-nums">
            <thead className="sticky top-0 z-10 bg-elevated text-xs text-muted">
              <tr className="border-b border-border text-left">
                <th scope="col" className="h-10 px-2.5 pl-3.5 font-medium whitespace-nowrap">标的</th>
                <th
                  scope="col"
                  className="h-10 px-2.5 font-medium whitespace-nowrap"
                  title="盈利公司看市盈率 P/E，亏损或高成长看企业价值/营收 EV/S；5年分位 P0 最低、P100 最高"
                >
                  主估值倍数 / 5年分位
                </th>
                <th
                  scope="col"
                  className="h-10 px-2.5 font-medium whitespace-nowrap"
                  title="按近 5 年平均净利率平滑后的盈利收益率，并对比 10Y 实际利率与标普长期回报；正超额表示相对大盘更有性价比"
                >
                  平滑盈利收益率 / 超额
                </th>
                <th
                  scope="col"
                  className="h-10 px-2.5 text-right font-medium whitespace-nowrap"
                  title="扣除股权激励（SBC）后的自由现金流 ÷ 企业价值；越高代表真实造血能力越强"
                >
                  真实自由现金流率
                </th>
                <th
                  scope="col"
                  className="h-10 px-2.5 pr-4 text-right font-medium whitespace-nowrap"
                  title="当前股价反推的未来 5 年增速 − 过去 3 年营收复合增速；负值偏保守，正值偏乐观；资本开支高峰或强周期极值自动标为失真"
                >
                  定价隐含增速差
                </th>
                <th scope="col" className="h-10 px-2.5 font-medium whitespace-nowrap">营收与毛利动量</th>
                <th scope="col" className="h-10 px-2.5 font-medium whitespace-nowrap">负债 / 现金跑道</th>
                <th scope="col" className="h-10 px-2.5 pr-3.5 font-medium whitespace-nowrap">体检结论 / 排雷</th>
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
                  const isPartialEmpty = Boolean(
                    isOk &&
                      vl &&
                      vl.verdict === 'na' &&
                      !isNum(vl.primary_multiple) &&
                      !isNum(vl.primary_multiple_pct_5y),
                  )
                  const lev = isOk && vl ? fmtLeverageOrRunway(vl) : { text: '—', tone: 'text-muted' }
                  const gap = isOk && vl ? classifyPricedInGapDisplay(vl) : null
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
                      <td className="px-2.5 py-3 pl-3.5 align-middle whitespace-nowrap">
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

                      {isPartialEmpty && vl ? (
                        <>
                          <td colSpan={6} className="px-2.5 py-3 align-middle text-muted" data-testid={`val-lite-partial-${row.symbol}`}>
                            财报历史或市值口径不足，暂无法生成完整估值指标
                          </td>
                          <td className="px-2.5 py-3 pr-3.5 align-middle">
                            <StatusBadge tone="neutral">{resolveVerdictBadgeText(vl)}</StatusBadge>
                          </td>
                        </>
                      ) : isOk && vl && gap ? (
                        <>
                          <td className="px-2.5 py-3 align-middle whitespace-nowrap font-mono">
                            <div className="flex flex-col gap-0.5">
                              <span className="inline-flex items-center gap-1.5 font-medium text-primary">
                                <span>{fmtPrimaryMultiple(vl)}</span>
                                {vl.primary_multiple_key !== 'ev_sales' &&
                                  isNum(vl.primary_multiple) &&
                                  vl.primary_multiple > 200 && (
                                    <span
                                      title={`极端高 P/E（${vl.primary_multiple.toFixed(1)}x）：盈利分母处于低谷/微利失真期，建议结合 EV/S 与自由现金流率综合判断`}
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
                                  : '历史不足 5Y'}
                              </span>
                            </div>
                          </td>
                          <td
                            className="px-2.5 py-3 align-middle whitespace-nowrap font-mono"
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
                          <td className="px-2.5 py-3 text-right align-middle whitespace-nowrap font-mono">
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
                            className="px-2.5 py-3 pr-4 text-right align-middle whitespace-nowrap"
                            title={gap.tooltip}
                          >
                            {gap.kind === 'capex_distorted' || gap.kind === 'cycle_base_distorted' ? (
                              <div
                                data-testid={`val-lite-gap-guard-${row.symbol}`}
                                className="inline-flex flex-col items-end gap-0.5"
                              >
                                <span className="rounded border border-warn/35 bg-warn/[0.10] px-1.5 py-px font-sans text-xs font-medium text-warn">
                                  {gap.label}
                                </span>
                                {gap.sub && (
                                  <span className="font-mono text-xs text-muted">{gap.sub}</span>
                                )}
                              </div>
                            ) : (
                              <span
                                className={cn(
                                  'font-mono',
                                  gap.tone === 'muted'
                                    ? 'text-muted'
                                    : gap.tone === 'pos'
                                      ? 'text-pos'
                                      : gap.tone === 'neg'
                                        ? 'text-neg'
                                        : 'text-warn',
                                )}
                              >
                                {gap.label}
                              </span>
                            )}
                          </td>
                          <td className="px-2.5 py-3 align-middle whitespace-nowrap font-mono">
                            <div className="flex flex-col gap-0.5">
                              <span className={cn(!isNum(vl.rev_yoy_pct) ? 'text-muted' : vl.rev_yoy_pct >= 0 ? 'text-pos' : 'text-neg')}>
                                营收 {fmtSignedPct(vl.rev_yoy_pct, 1)}
                              </span>
                              <span className={cn(!isNum(vl.gm_delta_4q_pp) ? 'text-muted' : vl.gm_delta_4q_pp >= 0 ? 'text-pos' : 'text-neg')}>
                                毛利 {fmtSignedPp(vl.gm_delta_4q_pp, 1)}
                              </span>
                            </div>
                          </td>
                          <td className={cn('px-2.5 py-3 align-middle whitespace-nowrap font-mono', lev.tone)}>
                            {lev.text}
                          </td>
                          <td className="px-2.5 py-3 pr-3.5 align-middle">
                            <div className="flex flex-col items-start gap-1">
                              <StatusBadge tone={VERDICT_TONE[vl.verdict]}>
                                {resolveVerdictBadgeText(vl)}
                              </StatusBadge>
                              <RedFlagBadges flags={vl.red_flags ?? []} />
                            </div>
                          </td>
                        </>
                      ) : (
                        <>
                          <td colSpan={6} className="px-2.5 py-3 align-middle text-muted" data-testid={`val-lite-na-${row.symbol}`}>
                            {resolveNaText(row)}
                          </td>
                          <td className="px-2.5 py-3 pr-3.5 align-middle">
                            <StatusBadge tone="neutral">{vl ? resolveVerdictBadgeText(vl) : '不适用'}</StatusBadge>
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
 * Compact Valuation Checkup Summary Strip embedded in `QuickFactDrawer` Tab 1 so individual inspection matches `/portfolio`.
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
      <section aria-label="轻量估值体检摘要" data-testid="quick-fact-val-lite-strip" className="py-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-table font-semibold text-primary">轻量估值体检</h3>
          <StatusBadge tone="neutral">{resolveVerdictBadgeText(valLite)}</StatusBadge>
        </div>
        <p className="mt-1.5 text-muted">{resolveNaText({ kind, val_lite: valLite })}</p>
      </section>
    )
  }

  const isPartialEmpty =
    valLite.verdict === 'na' &&
    !isNum(valLite.primary_multiple) &&
    !isNum(valLite.primary_multiple_pct_5y)
  if (isPartialEmpty) {
    return (
      <section aria-label="轻量估值体检摘要" data-testid="quick-fact-val-lite-strip" className="py-4 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-table font-semibold text-primary">轻量估值体检</h3>
          <StatusBadge tone="neutral">{resolveVerdictBadgeText(valLite)}</StatusBadge>
        </div>
        <p className="mt-1.5 text-muted">财报历史或市值口径不足，暂无法生成完整估值指标</p>
      </section>
    )
  }

  const lev = fmtLeverageOrRunway(valLite)
  const gap = classifyPricedInGapDisplay(valLite)
  return (
    <section
      aria-label="轻量估值体检摘要"
      data-testid="quick-fact-val-lite-strip"
      className="space-y-2.5 py-4 text-xs tabular-nums"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-table font-semibold text-primary">轻量估值体检</h3>
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge tone={VERDICT_TONE[valLite.verdict]}>{resolveVerdictBadgeText(valLite)}</StatusBadge>
          {valLite.filing_age_days != null && (
            <span className="font-mono text-muted">财报 {valLite.filing_age_days}天前</span>
          )}
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
        <div>
          <dt className="text-muted">主估值倍数 / 5年分位</dt>
          <dd className="font-mono font-medium text-primary">
            {fmtPrimaryMultiple(valLite)}
            {isNum(valLite.primary_multiple_pct_5y)
              ? ` · P${Math.round(valLite.primary_multiple_pct_5y)}`
              : ' · 历史不足 5Y'}
          </dd>
        </div>
        <div>
          <dt className="text-muted">平滑盈利收益率 / 超额</dt>
          <dd className="font-mono font-medium text-primary">
            {fmtPct(valLite.normalized_ep_pct, 2)} /{' '}
            <span className={isNum(valLite.macro_rel_excess_yield_pct) && valLite.macro_rel_excess_yield_pct >= 0 ? 'text-pos' : 'text-neg'}>
              {fmtSignedPct(valLite.macro_rel_excess_yield_pct, 2)}
            </span>
          </dd>
        </div>
        <div>
          <dt className="text-muted">真实自由现金流率</dt>
          <dd className="font-mono font-medium text-primary">{fmtPct(valLite.owner_fcf_yield_pct, 2)}</dd>
        </div>
        <div>
          <dt className="text-muted">定价隐含增速差</dt>
          <dd
            title={gap.tooltip}
            className={cn(
              'font-medium',
              gap.kind === 'capex_distorted' || gap.kind === 'cycle_base_distorted'
                ? 'text-warn'
                : 'font-mono text-primary',
            )}
          >
            {gap.label}
            {gap.sub ? <span className="ml-1 font-mono text-muted">({gap.sub})</span> : null}
          </dd>
        </div>
        <div>
          <dt className="text-muted">营收 / 毛利动量</dt>
          <dd className="font-mono font-medium text-primary">
            {fmtSignedPct(valLite.rev_yoy_pct, 1)} / {fmtSignedPp(valLite.gm_delta_4q_pp, 1)}
          </dd>
        </div>
        <div>
          <dt className="text-muted">负债 / 现金跑道</dt>
          <dd className={cn('font-mono font-medium', lev.tone)}>{lev.text}</dd>
        </div>
      </dl>

      <RedFlagBadges flags={valLite.red_flags ?? []} />
    </section>
  )
}
