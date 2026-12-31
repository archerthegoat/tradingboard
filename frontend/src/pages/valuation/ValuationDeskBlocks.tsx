import {
  AlertTriangle,
  ExternalLink,
  FileText,
  GripVertical,
  Info,
  Newspaper,
  RotateCcw,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react'
import { type FormEvent, useMemo, useState } from 'react'
import type {
  BubbleDiagnosticsModel,
  DcfHarnessResultModel,
  LogTsrWindowModel,
  MetricScorecardModel,
  MultipleMetricKey,
  NewsBriefItem,
  ScorecardMetricModel,
  ScorecardMetricRole,
  ValuationHarnessOverrides,
  ValuationHarnessResponse,
  ValuationMultipleHistoryResponse,
  WaccAndDurationModel,
} from '@/api/queries'
import type { HorizontalThreshold } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import {
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import { DRAG_TOOLTIP } from '@/components/dshDrag'
import { FairValueDumbbell } from '@/components/FairValueDumbbell'
import { DraggableContextBlock, ModuleCard } from '@/components/ModuleCard'
import { Segmented, StatusBadge } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { isSafeHttpsUrl } from '@/lib/urlAndLabels'
import { cn } from '@/lib/utils'
import {
  BETA_SOURCE_LABELS_ZH,
  cleanBubbleHeadlineZh,
  convertEpsToFwdPe,
  convertFwdPeToEps,
  fmtMultiple,
  fmtPctVal,
  fmtScorecardValue,
  fmtSignedPctVal,
  fmtUsdCompact,
  formatTrimmedNumber,
  formatTsrOffsettingTakeaway,
  hasActiveNumericOverrides,
  humanizeBubbleFlag,
  humanizeCatalystType,
  isFinNum,
  MISSING_INPUT_LABELS_ZH,
  MODEL_FAMILY_LABELS_ZH,
  MULTIPLE_KEY_LABELS_ZH,
  type OverrideDraftFormState,
  resolveBubbleVerdictBadge,
  RF_SOURCE_LABELS_ZH,
  ROLE_META_ZH,
  resolveForwardPeCompression,
  resolveMetricWarningText,
  SCALE_BUCKET_LABELS_ZH,
  SHARE_BASIS_STATUS_META_ZH,
} from './valuationDeskUtils'

// ---------------------------------------------------------------------------
// Block 1 — 四维估值泡沫与预期透支体检 (4-Pillar Bubble Diagnostics)
// ---------------------------------------------------------------------------

function LogTsrBarRow({ win }: { win: LogTsrWindowModel }) {
  const hasChanges =
    isFinNum(win.total_return_pct) &&
    isFinNum(win.fundamental_change_pct) &&
    isFinNum(win.multiple_change_pct)

  const hasAlignedShares =
    hasChanges &&
    win.attribution_mode !== 'offsetting' &&
    win.attribution_mode !== 'unavailable' &&
    isFinNum(win.fundamental_share_pct) &&
    isFinNum(win.multiple_expansion_share_pct)

  const fundChg = win.fundamental_change_pct ?? 0
  const multChg = win.multiple_change_pct ?? 0
  const oppositeSigns = (fundChg > 0 && multChg < 0) || (fundChg < 0 && multChg > 0)

  let fundBarLeftPct = 50
  let fundBarWidthPct = 0
  let multBarLeftPct = 50
  let multBarWidthPct = 0

  if (hasChanges) {
    if (oppositeSigns) {
      const maxMag = Math.max(Math.abs(fundChg), Math.abs(multChg), 1e-6)
      fundBarWidthPct = Number(((Math.abs(fundChg) / maxMag) * 50).toFixed(2))
      fundBarLeftPct = fundChg >= 0 ? 50 : Number((50 - fundBarWidthPct).toFixed(2))
      multBarWidthPct = Number(((Math.abs(multChg) / maxMag) * 50).toFixed(2))
      multBarLeftPct = multChg >= 0 ? 50 : Number((50 - multBarWidthPct).toFixed(2))
    } else {
      const sumMag = Math.max(Math.abs(fundChg) + Math.abs(multChg), 1e-6)
      fundBarWidthPct = Number(((Math.abs(fundChg) / sumMag) * 50).toFixed(2))
      multBarWidthPct = Number(((Math.abs(multChg) / sumMag) * 50).toFixed(2))
      if (fundChg >= 0 && multChg >= 0) {
        fundBarLeftPct = 50
        multBarLeftPct = Number((50 + fundBarWidthPct).toFixed(2))
      } else {
        fundBarLeftPct = Number((50 - fundBarWidthPct).toFixed(2))
        multBarLeftPct = Number((50 - fundBarWidthPct - multBarWidthPct).toFixed(2))
      }
    }
  }

  const fundBarTone = fundChg >= 0 ? 'bg-pos/85' : 'bg-neg/85'
  const multBarTone = oppositeSigns
    ? multChg >= 0
      ? 'bg-pos/85'
      : 'bg-neg/85'
    : multChg >= 0
      ? 'bg-pos/50'
      : 'bg-neg/50'

  const multLabel = win.multiple_key
    ? (MULTIPLE_KEY_LABELS_ZH[win.multiple_key] ?? '估值倍数')
    : '估值倍数'
  const offsettingTakeaway = !hasAlignedShares
    ? formatTsrOffsettingTakeaway(
        win.fundamental_change_pct,
        win.multiple_change_pct,
        win.total_return_pct,
      )
    : null

  return (
    <div className="space-y-1.5 rounded-lg border border-border bg-canvas/55 p-2.5 text-xs tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <span className="font-semibold text-primary">
          {win.horizon === '1Y' ? '近 1 年' : '近 3 年'}累计回报
          <span className="ml-1.5 font-normal text-muted">（{multLabel}）</span>
        </span>
        <span className={cn('font-mono font-semibold', changeColor(win.total_return_pct ?? null))}>
          {fmtSignedPctVal(win.total_return_pct, 1)}
        </span>
      </div>

      {hasChanges ? (
        <>
          <div
            data-testid={`tsr-diverging-bar-${win.horizon}`}
            aria-label={`${win.horizon} 以 0% 为中心的基本面与估值倍数发散归因条`}
            className="relative h-2.5 w-full overflow-hidden rounded-full bg-elevated"
          >
            <div
              data-testid={`tsr-bar-fund-${win.horizon}`}
              className={cn('absolute top-0 h-full transition-all', fundBarTone)}
              style={{ left: `${fundBarLeftPct}%`, width: `${fundBarWidthPct}%` }}
              title={`基本面变动 ${fmtSignedPctVal(win.fundamental_change_pct, 1)}`}
            />
            <div
              data-testid={`tsr-bar-mult-${win.horizon}`}
              className={cn('absolute top-0 h-full transition-all', multBarTone)}
              style={{ left: `${multBarLeftPct}%`, width: `${multBarWidthPct}%` }}
              title={`估值倍数变动 ${fmtSignedPctVal(win.multiple_change_pct, 1)}`}
            />
            <span
              aria-hidden="true"
              className="absolute top-0 left-1/2 h-full w-px -translate-x-1/2 bg-primary/45"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-secondary">
              基本面变动{' '}
              <strong
                data-testid={`tsr-fund-val-${win.horizon}`}
                className={cn('font-mono', changeColor(win.fundamental_change_pct ?? null))}
              >
                {fmtSignedPctVal(win.fundamental_change_pct, 1)}
              </strong>
              {hasAlignedShares ? ` （占 ${fmtPctVal(win.fundamental_share_pct, 1)}）` : null}
            </span>
            <span className="text-secondary">
              估值倍数变动{' '}
              <strong
                data-testid={`tsr-mult-val-${win.horizon}`}
                className={cn('font-mono', changeColor(win.multiple_change_pct ?? null))}
              >
                {fmtSignedPctVal(win.multiple_change_pct, 1)}
              </strong>
              {hasAlignedShares ? ` （占 ${fmtPctVal(win.multiple_expansion_share_pct, 1)}）` : null}
            </span>
          </div>

          {offsettingTakeaway && (
            <div
              data-testid={`tsr-offsetting-note-${win.horizon}`}
              className="text-xs text-secondary"
            >
              {offsettingTakeaway}
            </div>
          )}
        </>
      ) : (
        <div className="text-xs text-muted">历史窗口或正倍数样本不足，暂不强行归因</div>
      )}
    </div>
  )
}

export function BubbleDiagnosticsSection({
  symbol,
  asOf,
  route,
  data,
}: {
  symbol: string
  asOf: string | null
  route: string
  data: ValuationHarnessResponse
}) {
  const bub: BubbleDiagnosticsModel = data.bubble_diagnostics
  const p1 = bub.self_5y_expansion
  const p2 = bub.log_tsr
  const p3 = bub.expectations_base_rate
  const p4 = bub.sbc_dilution
  const verdictMeta = resolveBubbleVerdictBadge(
    bub.bubble_verdict,
    bub.active_flags,
    p1.percentile_5y,
  )
  const isFinancial = data.archetype.archetype === 'FINANCIAL'

  const peCompression = useMemo(
    () =>
      resolveForwardPeCompression(
        p3.forward_pe_compression,
        data.scorecard.forward_pe,
        data.price,
        data.estimates_status.eps_fy1,
      ),
    [data.estimates_status.eps_fy1, data.price, data.scorecard.forward_pe, p3.forward_pe_compression],
  )

  const p1Pct = isFinNum(p1.percentile_5y) ? Math.max(0, Math.min(100, p1.percentile_5y)) : null
  const fcfBook = data.valuation_facts?.fcf_ttm ?? null
  const fcfSbcAdj = data.scorecard.sbc_adj_fcf_ttm ?? null

  return (
    <ModuleCard
      moduleId={`valuation:bubble:${symbol}`}
      kind="valuation_bubble_diagnostics"
      title="四维估值泡沫与预期透支体检"
      subtitle="5年自比膨胀 · 对数收益归因 · 隐含增速基准率与高远期市盈率消化压力 · 股权激励稀释"
      asOf={asOf}
      route={route}
      symbols={[symbol]}
      testId="valuation-bubble-section"
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          <span data-testid="bubble-section-verdict-pill">
            <StatusBadge tone={verdictMeta.tone}>{verdictMeta.label}</StatusBadge>
          </span>
          {(bub.active_flags ?? []).map((flag) => (
            <StatusBadge key={flag} tone="warn">
              {humanizeBubbleFlag(flag)}
            </StatusBadge>
          ))}
        </div>
      }
      getContext={() => ({
        symbol,
        verdict_zh: verdictMeta.label,
        self_5y_pct: p1.percentile_5y ?? null,
        expansion_vs_median: p1.expansion_vs_median_ratio ?? null,
        tsr_1y_mult_share_pct: p2.window_1y.multiple_expansion_share_pct ?? null,
        implied_10y_cagr_pct: p3.implied_10y_rev_cagr_pct ?? null,
        base_rate_survival_pct: p3.historical_survival_prob_pct ?? null,
        fwd_pe: peCompression?.forwardPe ?? data.scorecard.forward_pe ?? null,
        sbc_to_rev_pct: p4.sbc_to_rev_pct ?? null,
        share_yoy_pct: p4.net_diluted_share_yoy_pct ?? null,
      })}
    >
      <div className="space-y-4">
        <div className="rounded-xl border border-border bg-elevated/60 px-4 py-3 text-xs leading-relaxed text-secondary">
          <div className="font-semibold text-primary">{cleanBubbleHeadlineZh(bub.bubble_headline)}</div>
          {(bub.bubble_bullets?.length ?? 0) > 0 && (
            <ul className="mt-1.5 list-disc space-y-1 pl-4 text-xs text-secondary">
              {(bub.bubble_bullets ?? []).map((line, idx) => (
                <li key={idx}>{line}</li>
              ))}
            </ul>
          )}
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {/* Card 1: 5Y Self Multiple Expansion */}
          <DraggableContextBlock
            moduleId={`valuation:bubble-p1:${symbol}`}
            kind="valuation_pillar_5y_expansion"
            title={`${symbol} 5年自比估值膨胀`}
            asOf={asOf}
            route={route}
            symbols={[symbol]}
            testId="bubble-card-self-5y"
            getContext={() => ({
              symbol,
              multiple: p1.multiple_label ?? null,
              current: p1.current ?? null,
              median_5y: p1.median_5y ?? null,
              expansion_ratio: p1.expansion_vs_median_ratio ?? null,
              trough_ratio: p1.trough_to_now_ratio ?? null,
              percentile_5y: p1.percentile_5y ?? null,
            })}
            className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-surface p-4 tabular-nums"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-primary">1. 5年自比估值膨胀</h3>
                <p className="text-xs text-muted">
                  核心历史锚：{p1.multiple_label ?? '历史主锚样本不足'}
                </p>
              </div>
              <StatusBadge tone={p1.flagged ? 'warn' : 'neutral'}>
                {p1.flagged ? '5年分位拉伸' : '分位常态'}
              </StatusBadge>
            </div>

            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                <div className="text-muted">当前 vs 5Y中位</div>
                <div className="mt-0.5 font-mono font-semibold text-primary">
                  {fmtMultiple(p1.current)} / {fmtMultiple(p1.median_5y)}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                <div className="text-muted">较中位膨胀倍数</div>
                <div className={cn('mt-0.5 font-mono font-semibold', p1.flagged ? 'text-warn' : 'text-primary')}>
                  {fmtMultiple(p1.expansion_vs_median_ratio)}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                <div className="text-muted">5Y谷底至今扩张</div>
                <div className="mt-0.5 font-mono font-semibold text-primary">
                  {fmtMultiple(p1.trough_to_now_ratio)}
                </div>
              </div>
            </div>

            <div className="space-y-1.5 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-muted">5年历史分位（样本 {p1.sample_days} 交易日）</span>
                <span className="font-mono font-semibold text-primary">
                  {p1Pct !== null ? `${p1Pct.toFixed(1)}%` : '样本不足'}
                  {isFinNum(p1.log_z_score) ? ` · 对数偏离 ${p1.log_z_score >= 0 ? '+' : ''}${p1.log_z_score.toFixed(2)}σ` : ''}
                </span>
              </div>
              <div
                aria-label="5年历史估值分位条"
                className="relative h-2.5 w-full overflow-hidden rounded-full bg-elevated"
              >
                {p1Pct !== null && (
                  <div
                    className={cn(
                      'h-full rounded-full transition-all',
                      p1Pct >= 90 ? 'bg-neg' : p1Pct >= 80 ? 'bg-warn' : 'bg-info',
                    )}
                    style={{ width: `${p1Pct}%` }}
                  />
                )}
              </div>
              <div className="flex items-center justify-between font-mono text-xs text-muted">
                <span>谷底 {fmtMultiple(p1.min_5y)}</span>
                <span>中位 {fmtMultiple(p1.median_5y)}</span>
                <span>80分位 {fmtMultiple(p1.p80_5y)}</span>
                <span>95分位 {fmtMultiple(p1.p95_5y)}</span>
              </div>
            </div>
          </DraggableContextBlock>

          {/* Card 2: Log TSR Return Attribution */}
          <DraggableContextBlock
            moduleId={`valuation:bubble-p2:${symbol}`}
            kind="valuation_pillar_log_tsr"
            title={`${symbol} 收益归因拆解（基本面 vs 估值倍数）`}
            asOf={asOf}
            route={route}
            symbols={[symbol]}
            testId="bubble-card-log-tsr"
            getContext={() => ({
              symbol,
              flagged: p2.flagged,
              ret_1y_pct: p2.window_1y.total_return_pct ?? null,
              fund_share_1y_pct: p2.window_1y.fundamental_share_pct ?? null,
              mult_share_1y_pct: p2.window_1y.multiple_expansion_share_pct ?? null,
              ret_3y_pct: p2.window_3y.total_return_pct ?? null,
              mult_share_3y_pct: p2.window_3y.multiple_expansion_share_pct ?? null,
            })}
            className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-surface p-4 tabular-nums"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-primary">
                  2. 收益归因拆解（基本面 vs 估值倍数）
                </h3>
                <p className="text-xs text-muted">
                  对数总回报拆分：识别涨幅来自业绩兑现还是单纯拔高估值倍数
                </p>
              </div>
              <StatusBadge tone={p2.flagged ? 'neg' : 'neutral'}>
                {p2.flagged ? '拔估值驱动过热' : '归因均衡'}
              </StatusBadge>
            </div>

            <div className="space-y-2">
              <LogTsrBarRow win={p2.window_1y} />
              <LogTsrBarRow win={p2.window_3y} />
            </div>
          </DraggableContextBlock>

          {/* Card 3: Reverse DCF vs Mauboussin Base Rate & Forward P/E >= 40x Compression */}
          <DraggableContextBlock
            moduleId={`valuation:bubble-p3:${symbol}`}
            kind="valuation_pillar_base_rate"
            title={`${symbol} 隐含增速基准率与远期 P/E 消化压力`}
            asOf={asOf}
            route={route}
            symbols={[symbol]}
            testId="bubble-card-base-rate"
            getContext={() => ({
              symbol,
              revenue_bucket: p3.revenue_scale_bucket ?? null,
              implied_10y_cagr_pct: p3.implied_10y_rev_cagr_pct ?? null,
              survival_prob_pct: p3.historical_survival_prob_pct ?? null,
              fwd_pe: peCompression?.forwardPe ?? null,
              req_5y_flat_pct: peCompression?.req5yFlatPct ?? null,
              req_5y_10tsr_pct: peCompression?.req5y10TsrPct ?? null,
              req_10y_flat_pct: peCompression?.req10yFlatPct ?? null,
              req_10y_10tsr_pct: peCompression?.req10y10TsrPct ?? null,
            })}
            className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-surface p-4 tabular-nums"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-primary">
                  3. 隐含增速 vs 历史基准率 & 远期 P/E 消化压力
                </h3>
                <p className="text-xs text-muted">
                  反向 DCF 隐含 10 年复合增速对照 Mauboussin 同规模企业历史达标胜率
                </p>
              </div>
              <StatusBadge tone={p3.flagged || peCompression ? 'warn' : 'neutral'}>
                {p3.flagged ? '隐含增速透支' : peCompression ? '高倍数压缩测试' : '基准率可解释'}
              </StatusBadge>
            </div>

            <div className="grid grid-cols-3 gap-2 text-xs">
              <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                <div className="text-muted">
                  {isFinancial ? '隐含10年净资产增速' : '反向DCF隐含10Y增速'}
                </div>
                <div className="mt-0.5 font-mono font-semibold text-primary">
                  {fmtPctVal(p3.implied_10y_rev_cagr_pct, 1)}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                <div className="text-muted">同体量分档</div>
                <div className="mt-0.5 font-medium text-primary">
                  {p3.revenue_scale_bucket
                    ? (SCALE_BUCKET_LABELS_ZH[p3.revenue_scale_bucket] ?? p3.revenue_scale_bucket)
                    : '—'}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                <div className="text-muted">历史10年达标率</div>
                <div
                  className={cn(
                    'mt-0.5 font-mono font-semibold',
                    isFinNum(p3.historical_survival_prob_pct) && p3.historical_survival_prob_pct < 5
                      ? 'text-neg'
                      : 'text-primary',
                  )}
                >
                  {isFinancial ? '不适用金融口径' : fmtPctVal(p3.historical_survival_prob_pct, 1)}
                </div>
              </div>
            </div>

            {peCompression ? (
              <div
                data-testid="fwd-pe-compression-box"
                className="space-y-2 rounded-lg border border-warn/35 bg-warn/[0.06] p-3 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="font-semibold text-primary">
                    高远期 P/E 估值回归消化压力（{peCompression.forwardPe.toFixed(1)}× → {peCompression.targetExitPe.toFixed(0)}× 稳态）
                  </span>
                  <span className="text-warn">所需年化 EPS 复合增速</span>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div className="rounded border border-border bg-surface/90 px-2.5 py-1.5">
                    <div className="text-muted">5年回归 25×（股价持平）</div>
                    <div
                      data-testid="pe-comp-5y-flat"
                      className="mt-0.5 font-mono font-semibold text-primary"
                    >
                      {fmtSignedPctVal(peCompression.req5yFlatPct, 1)}/年
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/90 px-2.5 py-1.5">
                    <div className="text-muted">5年回归 25×（年化 +10% 回报）</div>
                    <div
                      data-testid="pe-comp-5y-10tsr"
                      className="mt-0.5 font-mono font-semibold text-warn"
                    >
                      {fmtSignedPctVal(peCompression.req5y10TsrPct, 1)}/年
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/90 px-2.5 py-1.5">
                    <div className="text-muted">10年回归 25×（股价持平）</div>
                    <div
                      data-testid="pe-comp-10y-flat"
                      className="mt-0.5 font-mono font-semibold text-primary"
                    >
                      {fmtSignedPctVal(peCompression.req10yFlatPct, 1)}/年
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/90 px-2.5 py-1.5">
                    <div className="text-muted">10年回归 25×（年化 +10% 回报）</div>
                    <div
                      data-testid="pe-comp-10y-10tsr"
                      className="mt-0.5 font-mono font-semibold text-warn"
                    >
                      {fmtSignedPctVal(peCompression.req10y10TsrPct, 1)}/年
                    </div>
                  </div>
                </div>
              </div>
            ) : (
              <div className="rounded-lg border border-border bg-canvas/55 px-3 py-2 text-xs text-muted">
                {isFinNum(data.scorecard.forward_pe)
                  ? `当前远期 P/E 为 ${data.scorecard.forward_pe.toFixed(1)}×（未触发 >= 40× 高倍数压缩警戒；可在下方调参栏输入任意远期 P/E 压测）。`
                  : '当前暂无远期 EPS 共识；可在下方无状态调参栏输入「市场远期 P/E (×)」或「远期 EPS ($)」一键测算 25× 回归所需增速。'}
              </div>
            )}
          </DraggableContextBlock>

          {/* Card 4: SBC & Share Dilution Drag */}
          <DraggableContextBlock
            moduleId={`valuation:bubble-p4:${symbol}`}
            kind="valuation_pillar_sbc_dilution"
            title={`${symbol} SBC 股权激励与稀释拖累`}
            asOf={asOf}
            route={route}
            symbols={[symbol]}
            testId="bubble-card-sbc-dilution"
            getContext={() => ({
              symbol,
              sbc_to_rev_pct: p4.sbc_to_rev_pct ?? null,
              sbc_to_fcf_pct: p4.sbc_to_fcf_pct ?? null,
              fcf_book_usd: fcfBook,
              fcf_sbc_adj_usd: fcfSbcAdj,
              share_yoy_pct: p4.net_diluted_share_yoy_pct ?? null,
            })}
            className="flex flex-col justify-between gap-3 rounded-xl border border-border bg-surface p-4 tabular-nums"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="text-sm font-semibold text-primary">4. SBC 股权激励与稀释拖累</h3>
                <p className="text-xs text-muted">
                  对比账面自由现金流与全额扣除股权激励后的真实股东自由现金流
                </p>
              </div>
              <StatusBadge tone={p4.flagged ? 'warn' : 'neutral'}>
                {p4.flagged ? '股权激励稀释拖累' : '摊薄可控'}
              </StatusBadge>
            </div>

            <div className="grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-lg border border-border bg-canvas/60 px-3 py-2">
                <div className="text-muted">SBC / 营收 (TTM)</div>
                <div className="mt-0.5 font-mono font-semibold text-primary">
                  {fmtPctVal(p4.sbc_to_rev_pct, 1)}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-3 py-2">
                <div className="text-muted">SBC / 账面 FCF</div>
                <div className="mt-0.5 font-mono font-semibold text-primary">
                  {isFinancial
                    ? '不适用金融口径'
                    : isFinNum(p4.sbc_to_fcf_pct)
                      ? fmtPctVal(p4.sbc_to_fcf_pct, 1)
                      : isFinNum(fcfBook) && fcfBook <= 0
                        ? '账面 FCF ≤ 0'
                        : '—'}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-3 py-2">
                <div className="text-muted">账面 FCF vs 扣 SBC 真实 FCF</div>
                <div className="mt-0.5 font-mono font-semibold text-primary">
                  {isFinancial ? (
                    <span className="font-sans text-muted">金融机构不适用 FCF</span>
                  ) : (
                    <>
                      <span>{fmtUsdCompact(fcfBook)}</span>
                      <span className="mx-1 text-muted">→</span>
                      <span className={cn(isFinNum(fcfSbcAdj) && fcfSbcAdj < 0 ? 'text-neg' : 'text-pos')}>
                        {fmtUsdCompact(fcfSbcAdj)}
                      </span>
                    </>
                  )}
                </div>
              </div>
              <div className="rounded-lg border border-border bg-canvas/60 px-3 py-2">
                <div className="text-muted">稀释总股本同比 (YoY)</div>
                <div
                  className={cn(
                    'mt-0.5 font-mono font-semibold',
                    isFinNum(p4.net_diluted_share_yoy_pct)
                      ? p4.net_diluted_share_yoy_pct > 2
                        ? 'text-neg'
                        : p4.net_diluted_share_yoy_pct < 0
                          ? 'text-pos'
                          : 'text-primary'
                      : 'text-muted',
                  )}
                >
                  {fmtSignedPctVal(p4.net_diluted_share_yoy_pct, 2)}
                </div>
              </div>
            </div>

            <div className="rounded-lg border border-border bg-canvas/55 px-3 py-2 text-xs text-secondary">
              {isFinancial
                ? '金融机构按 GAAP 净利润与净资产核算（已扣除股权薪酬），重点观察股本净回购或增发摊薄。'
                : `过去 12 个月股权激励费用 ${fmtUsdCompact(data.valuation_facts?.sbc_ttm)}；扣 SBC 自由现金流利润率 ${fmtPctVal(data.scorecard.sbc_adj_fcf_margin_pct, 1)}。`}
            </div>
          </DraggableContextBlock>
        </div>
      </div>
    </ModuleCard>
  )
}

// ---------------------------------------------------------------------------
// Block 2 — 分阶段估值指标用法与避坑计分卡 (Archetype-Aware Scorecard)
// ---------------------------------------------------------------------------

type RoleFilterKey = 'all' | ScorecardMetricRole

function ScorecardMetricCard({ item }: { item: ScorecardMetricModel }) {
  const warning = resolveMetricWarningText(item.role, item.warning_code, item.usage_note)
  const roleMeta = ROLE_META_ZH[item.role]

  return (
    <div
      data-testid={`scorecard-metric-${item.key}`}
      data-metric-role={item.role}
      className={cn(
        'flex flex-col justify-between gap-2.5 rounded-xl border p-3.5 text-xs tabular-nums',
        item.role === 'primary'
          ? 'border-pos/30 bg-pos/[0.03]'
          : item.role === 'suppressed'
            ? 'border-warn/35 bg-warn/[0.04]'
            : 'border-border bg-surface',
      )}
    >
      <div className="space-y-1">
        <div className="flex flex-wrap items-start justify-between gap-1.5">
          <span className="font-semibold text-primary">{item.label}</span>
          <StatusBadge tone={roleMeta.tone}>{roleMeta.label}</StatusBadge>
        </div>

        <div className="flex flex-wrap items-baseline justify-between gap-2 pt-0.5">
          <span
            className={cn(
              'font-mono text-base font-semibold',
              item.role === 'suppressed' ? 'text-muted line-through decoration-warn/60' : 'text-primary',
            )}
          >
            {fmtScorecardValue(item.value, item.unit, item.role)}
          </span>
          {(isFinNum(item.median_5y) || isFinNum(item.percentile_5y)) && (
            <span className="font-mono text-xs text-muted">
              {isFinNum(item.median_5y) ? `5Y中位 ${fmtMultiple(item.median_5y)}` : ''}
              {isFinNum(item.median_5y) && isFinNum(item.percentile_5y) ? ' · ' : ''}
              {isFinNum(item.percentile_5y) ? `分位 ${item.percentile_5y.toFixed(0)}%` : ''}
            </span>
          )}
        </div>
      </div>

      <div className="space-y-1.5">
        <p className="m-0 leading-relaxed text-secondary">
          <span className="font-medium text-primary">怎么看：</span>
          {item.usage_note}
        </p>
        {warning && (
          <div
            data-testid={`scorecard-warning-${item.key}`}
            className="rounded-lg border border-warn/35 bg-warn/[0.08] px-2.5 py-2 leading-relaxed text-warn"
          >
            <div className="flex items-center gap-1 font-semibold">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>避坑提示 · {warning.badge}</span>
            </div>
            <p className="mt-0.5 mb-0 text-xs text-secondary">{warning.text}</p>
          </div>
        )}
      </div>
    </div>
  )
}

export function ArchetypeScorecardSection({
  symbol,
  asOf,
  route,
  data,
}: {
  symbol: string
  asOf: string | null
  route: string
  data: ValuationHarnessResponse
}) {
  const sc: MetricScorecardModel = data.scorecard
  const [roleFilter, setRoleFilter] = useState<RoleFilterKey>('all')

  const grouped = useMemo(() => {
    const primary: ScorecardMetricModel[] = []
    const secondary: ScorecardMetricModel[] = []
    const suppressed: ScorecardMetricModel[] = []
    for (const m of sc.metrics ?? []) {
      if (m.role === 'primary') primary.push(m)
      else if (m.role === 'suppressed') suppressed.push(m)
      else secondary.push(m)
    }
    return { primary, secondary, suppressed }
  }, [sc.metrics])

  const filterOptions = useMemo(
    () =>
      [
        { value: 'all' as const, label: `全部分组 (${sc.metrics?.length ?? 0})` },
        { value: 'primary' as const, label: `核心主锚 (${grouped.primary.length})` },
        { value: 'secondary' as const, label: `辅助参考 (${grouped.secondary.length})` },
        { value: 'suppressed' as const, label: `失真警示 (${grouped.suppressed.length})` },
      ] as const,
    [grouped.primary.length, grouped.secondary.length, grouped.suppressed.length, sc.metrics?.length],
  )

  const visibleRoles: ScorecardMetricRole[] =
    roleFilter === 'all' ? ['primary', 'secondary', 'suppressed'] : [roleFilter]

  return (
    <ModuleCard
      moduleId={`valuation:scorecard:${symbol}`}
      kind="valuation_archetype_scorecard"
      title="分阶段估值指标用法与避坑计分卡"
      subtitle={`按「${data.archetype.archetype_label}」自动区分核心定价主锚、辅助对照与当前阶段失真指标`}
      asOf={asOf}
      route={route}
      symbols={[symbol]}
      testId="valuation-scorecard-section"
      actions={
        <Segmented<RoleFilterKey>
          ariaLabel="估值指标角色筛选"
          size="xs"
          value={roleFilter}
          options={filterOptions}
          onChange={setRoleFilter}
        />
      }
      getContext={() => ({
        symbol,
        archetype_zh: data.archetype.archetype_label,
        primary_count: grouped.primary.length,
        suppressed_count: grouped.suppressed.length,
        forward_pe: sc.forward_pe ?? null,
        ev_to_sbc_adj_fcf: sc.ev_to_sbc_adj_fcf ?? null,
        rule_of_x: sc.rule_of_x ?? null,
        ev_sales: sc.ev_sales ?? null,
        pb: sc.pb ?? null,
        justified_pb: sc.justified_pb ?? null,
      })}
    >
      <div className="space-y-5">
        {visibleRoles.map((roleKey) => {
          const items = grouped[roleKey]
          const meta = ROLE_META_ZH[roleKey]
          return (
            <section
              key={roleKey}
              aria-label={meta.label}
              data-testid={`scorecard-group-${roleKey}`}
              className="space-y-2.5"
            >
              <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border pb-1.5">
                <div className="flex items-center gap-2">
                  <StatusBadge tone={meta.tone}>{meta.label}</StatusBadge>
                  <span className="text-xs text-muted">{meta.subtitle}</span>
                </div>
                <span className="font-mono text-xs text-muted">{items.length} 项指标</span>
              </div>

              {items.length === 0 ? (
                <div className="rounded-lg border border-dashed border-border px-3 py-3 text-xs text-muted">
                  当前分型下无此分组指标。
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                  {items.map((item) => (
                    <ScorecardMetricCard key={item.key} item={item} />
                  ))}
                </div>
              )}
            </section>
          )
        })}

        {/* 4-Quarter Financial Quality Footer */}
        <div className="rounded-xl border border-border bg-elevated/55 px-4 py-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-primary">近 4 季财务含金量交叉核验</span>
            <div className="flex flex-wrap items-center gap-2 font-mono">
              {sc.quality.gross_margin_trend && (
                <StatusBadge
                  tone={
                    sc.quality.gross_margin_trend === '改善'
                      ? 'pos'
                      : sc.quality.gross_margin_trend === '承压'
                        ? 'warn'
                        : 'neutral'
                  }
                >
                  毛利率趋势：{sc.quality.gross_margin_trend}
                </StatusBadge>
              )}
              {isFinNum(sc.quality.ttm_cfo_to_net_income) && (
                <StatusBadge tone={sc.quality.cfo_quality_warning ? 'warn' : 'neutral'}>
                  经营现金流 / 净利润：{sc.quality.ttm_cfo_to_net_income.toFixed(2)}×
                </StatusBadge>
              )}
              {sc.quality.ar_outpacing_revenue_warning && (
                <StatusBadge tone="warn">应收账款增速显著快于营收</StatusBadge>
              )}
            </div>
          </div>
          {(sc.quality.notes?.length ?? 0) > 0 && (
            <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-secondary">
              {(sc.quality.notes ?? []).map((note, idx) => (
                <li key={idx}>{note}</li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </ModuleCard>
  )
}

// ---------------------------------------------------------------------------
// Block 3 — 固定三情景 DCF 模型、WACC/股权久期与纯 GET 交互调参
// ---------------------------------------------------------------------------

export function DcfAndOverridesSection({
  symbol,
  asOf,
  route,
  data,
  committedOverrides,
  draft,
  onDraftChange,
  onApplySubmit,
  onResetOverrides,
  inlineError,
  isFetchingOverrides,
}: {
  symbol: string
  asOf: string | null
  route: string
  data: ValuationHarnessResponse
  committedOverrides: ValuationHarnessOverrides
  draft: OverrideDraftFormState
  onDraftChange: (next: OverrideDraftFormState) => void
  onApplySubmit: (e: FormEvent) => void
  onResetOverrides: () => void
  inlineError: string | null
  isFetchingOverrides: boolean
}) {
  const dcf: DcfHarnessResultModel = data.dcf_harness
  const wd: WaccAndDurationModel = data.wacc_duration
  const isFinancial = data.archetype.archetype === 'FINANCIAL'
  const hasOverrides = hasActiveNumericOverrides(committedOverrides)

  const scenarios = dcf.scenarios ?? []
  const bearCase = scenarios.find((s) => s.case === 'bear') ?? null
  const baseCase = scenarios.find((s) => s.case === 'base') ?? null
  const bullCase = scenarios.find((s) => s.case === 'bull') ?? null

  const defaultFwdEpsPlaceholder = isFinNum(data.valuation_facts?.eps_fy1)
    ? formatTrimmedNumber(data.valuation_facts.eps_fy1, 2)
    : '无预期'
  const defaultFwdPePlaceholder = isFinNum(data.scorecard.forward_pe)
    ? formatTrimmedNumber(data.scorecard.forward_pe, 1)
    : '如 170'
  const defaultFwdRevPlaceholder = isFinNum(data.valuation_facts?.revenue_fy1)
    ? formatTrimmedNumber(data.valuation_facts.revenue_fy1 / 1e9, 2)
    : isFinNum(data.valuation_facts?.revenue_ttm)
      ? `TTM ${formatTrimmedNumber(data.valuation_facts.revenue_ttm / 1e9, 2)}`
      : '如 12.5'
  const defaultRevGPlaceholder = isFinNum(baseCase?.yr1_growth_pct)
    ? formatTrimmedNumber(baseCase.yr1_growth_pct, 1)
    : '自动'
  const defaultMarginPlaceholder = isFinNum(dcf.steady_state_margin_or_roe_pct)
    ? formatTrimmedNumber(dcf.steady_state_margin_or_roe_pct, 1)
    : '自动'

  const handleFwdPeHelperChange = (rawPe: string) => {
    const convertedEps = convertFwdPeToEps(data.price, rawPe)
    onDraftChange({
      ...draft,
      fwdPeHelper: rawPe,
      fwdEps: convertedEps !== null ? formatTrimmedNumber(convertedEps, 4) : '',
    })
  }

  const handleFwdEpsChange = (rawEps: string) => {
    const parsed = Number(rawEps.trim())
    const syncedPe =
      rawEps.trim() !== '' && Number.isFinite(parsed) && parsed > 0
        ? convertEpsToFwdPe(data.price, parsed)
        : ''
    onDraftChange({
      ...draft,
      fwdEps: rawEps,
      fwdPeHelper: syncedPe,
    })
  }

  return (
    <ModuleCard
      moduleId={`valuation:dcf:${symbol}`}
      kind="valuation_dcf_harness"
      title="固定三情景 DCF 模型、股权久期与无状态调参"
      subtitle={`${dcf.model_label || MODEL_FAMILY_LABELS_ZH[dcf.model_family]} · ${dcf.sbc_treatment}`}
      asOf={asOf}
      route={route}
      symbols={[symbol]}
      testId="valuation-dcf-section"
      actions={
        hasOverrides ? (
          <StatusBadge tone="violet">URL 无状态调参生效中</StatusBadge>
        ) : (
          <StatusBadge tone="neutral">默认 PIT 财报参数</StatusBadge>
        )
      }
      getContext={() => ({
        symbol,
        model_zh: dcf.model_label || MODEL_FAMILY_LABELS_ZH[dcf.model_family],
        price: data.price ?? null,
        bear_fv: bearCase?.fair_value_per_share ?? null,
        base_fv: baseCase?.fair_value_per_share ?? null,
        bull_fv: bullCase?.fair_value_per_share ?? null,
        base_upside_pct: baseCase?.upside_pct ?? null,
        wacc_pct: wd.wacc_pct,
        g_term_pct: wd.g_term_pct,
        modified_duration_yr: wd.modified_duration_years ?? null,
        shock_plus_100bp_pct: wd.rate_shock_plus_100bp_pct ?? null,
        has_overrides: hasOverrides,
      })}
    >
      <div className="space-y-5">
        {/* Pure-GET Interactive Override Bar */}
        <form
          onSubmit={onApplySubmit}
          data-no-drag
          aria-label="无状态估值参数调节栏"
          data-testid="valuation-override-form"
          className="space-y-3 rounded-xl border border-info/30 bg-info/[0.04] p-4 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 font-semibold text-primary">
              <SlidersHorizontal className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>纯查询参数交互调参（URL 实时同步 · 不写库）</span>
            </div>
            <span className="text-xs text-muted">{data.stateless_notice}</span>
          </div>

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
            <label className="flex flex-col gap-1">
              <span className="font-medium text-info">市场远期 P/E (×)</span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-fwd-pe-input"
                aria-label="市场远期 P/E (×)"
                placeholder={defaultFwdPePlaceholder}
                value={draft.fwdPeHelper}
                onChange={(e) => handleFwdPeHelperChange(e.target.value)}
                className="h-8 rounded-md border border-info/40 bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-medium text-secondary">远期 EPS ($)</span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-fwd-eps-input"
                aria-label="远期 EPS ($)"
                placeholder={defaultFwdEpsPlaceholder}
                value={draft.fwdEps}
                onChange={(e) => handleFwdEpsChange(e.target.value)}
                className="h-8 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-medium text-secondary">远期营收 ($B)</span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-fwd-rev-input"
                aria-label="远期营收 ($B)"
                placeholder={defaultFwdRevPlaceholder}
                value={draft.fwdRevBillions}
                onChange={(e) => onDraftChange({ ...draft, fwdRevBillions: e.target.value })}
                className="h-8 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-medium text-secondary">首年增速 (%)</span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-rev-g-base-input"
                aria-label="首年增速 (%)"
                placeholder={defaultRevGPlaceholder}
                value={draft.revGBase}
                onChange={(e) => onDraftChange({ ...draft, revGBase: e.target.value })}
                className="h-8 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-medium text-secondary">
                {isFinancial ? '稳态利润率 / ROE (%)' : '稳态利润率 (%)'}
              </span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-margin-term-input"
                aria-label="稳态利润率 (%)"
                placeholder={defaultMarginPlaceholder}
                value={draft.marginTerm}
                onChange={(e) => onDraftChange({ ...draft, marginTerm: e.target.value })}
                className="h-8 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-medium text-secondary">折现率 WACC (%)</span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-wacc-input"
                aria-label="折现率 WACC (%)"
                placeholder={formatTrimmedNumber(wd.wacc_pct, 2)}
                value={draft.wacc}
                onChange={(e) => onDraftChange({ ...draft, wacc: e.target.value })}
                className="h-8 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>

            <label className="flex flex-col gap-1">
              <span className="font-medium text-secondary">永续增速 (%)</span>
              <input
                type="text"
                inputMode="decimal"
                data-testid="override-g-term-input"
                aria-label="永续增速 (%)"
                placeholder={formatTrimmedNumber(wd.g_term_pct, 2)}
                value={draft.gTerm}
                onChange={(e) => onDraftChange({ ...draft, gTerm: e.target.value })}
                className="h-8 rounded-md border border-border-strong bg-surface px-2.5 font-mono text-xs text-primary outline-none placeholder:text-muted focus:border-info"
              />
            </label>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
            <span className="text-xs text-secondary">
              提示：输入「市场远期 P/E (×)」（如 170）可按现价自动换算{' '}
              <code className="font-mono text-primary">远期 EPS = 现价 ÷ 远期 P/E</code>
              ，点击「应用重算」即通过 URL 查询重算全套泡沫与 DCF 指标。
            </span>
            <div className="flex shrink-0 items-center gap-2">
              <button
                type="button"
                data-testid="override-reset-btn"
                onClick={onResetOverrides}
                className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-surface px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>重置默认</span>
              </button>
              <button
                type="submit"
                data-testid="override-apply-btn"
                disabled={isFetchingOverrides}
                className="inline-flex h-8 items-center gap-1 rounded-md border border-info/45 bg-info/15 px-3.5 text-xs font-semibold text-info transition-colors hover:bg-info/25 hover:text-primary disabled:opacity-50"
              >
                <span>{isFetchingOverrides ? '重算中…' : '应用重算'}</span>
              </button>
            </div>
          </div>

          {inlineError && (
            <div
              role="alert"
              data-testid="valuation-override-error"
              className="flex items-start gap-2 rounded-lg border border-neg/35 bg-neg/10 px-3 py-2 text-xs text-neg"
            >
              <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>参数校验未通过：{inlineError}</span>
            </div>
          )}
        </form>

        {/* Scenarios + WACC/Duration Two-Column Layout */}
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
          {/* Left 7 cols: Bear / Base / Bull Range + Scenario Cards */}
          <div className="space-y-4 xl:col-span-7">
            {scenarios.length > 0 && bearCase && baseCase && bullCase ? (
              <>
                <div className="rounded-xl border border-border bg-surface p-4">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-semibold text-primary">
                      三情景每股公允价值区间 vs 现价 {isFinNum(data.price) ? `$${price(data.price)}` : '—'}
                    </span>
                    <span className="font-mono text-secondary">
                      距基准情景{' '}
                      <strong className={changeColor(baseCase.upside_pct)}>
                        {fmtSignedPctVal(baseCase.upside_pct, 1)}
                      </strong>
                    </span>
                  </div>
                  <FairValueDumbbell
                    bear={bearCase.fair_value_per_share}
                    base={baseCase.fair_value_per_share}
                    bull={bullCase.fair_value_per_share}
                    currentPrice={data.price}
                    ariaLabel={`${symbol} 三情景 DCF 公允价值区间`}
                  />
                  {dcf.steady_state_margin_note && (
                    <div
                      data-testid="dcf-steady-state-margin-note"
                      className="mt-3 flex items-start gap-2 border-l-2 border-warn pl-3 text-xs leading-relaxed text-secondary"
                    >
                      <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
                      <span>{dcf.steady_state_margin_note}</span>
                    </div>
                  )}
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  {scenarios.map((scItem) => {
                    const isBase = scItem.case === 'base'
                    const titleZh =
                      scItem.case === 'bear'
                        ? '悲观情景'
                        : scItem.case === 'bull'
                          ? '乐观情景'
                          : '基准情景'
                    return (
                      <div
                        key={scItem.case}
                        data-testid={`dcf-scenario-${scItem.case}`}
                        className={cn(
                          'space-y-2 rounded-xl border p-3.5 text-xs tabular-nums',
                          isBase ? 'border-info/40 bg-info/[0.05]' : 'border-border bg-surface',
                        )}
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-primary">{titleZh}</span>
                          <span className={cn('font-mono font-semibold', changeColor(scItem.upside_pct))}>
                            {fmtSignedPctVal(scItem.upside_pct, 1)}
                          </span>
                        </div>
                        <div className="font-mono text-lg font-semibold text-primary">
                          ${price(scItem.fair_value_per_share)}
                        </div>
                        <div className="space-y-1 border-t border-border pt-2 text-xs text-secondary">
                          <div className="flex justify-between">
                            <span className="text-muted">首年增速</span>
                            <span className="font-mono text-primary">{fmtPctVal(scItem.yr1_growth_pct, 1)}</span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-muted">10年复合增速</span>
                            <span className="font-mono text-primary">{fmtPctVal(scItem.implied_10y_cagr_pct, 1)}</span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-muted">{isFinancial ? '稳态 ROE' : '稳态利润率'}</span>
                            <span className="font-mono text-primary">
                              {fmtPctVal(scItem.target_margin_or_roe_pct, 1)}
                            </span>
                          </div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </>
            ) : (
              <div
                data-testid="dcf-unavailable-box"
                className="rounded-xl border border-dashed border-border-strong bg-elevated/50 p-4 text-xs text-secondary"
              >
                <div className="font-semibold text-primary">
                  当前未生成 DCF 情景估值（{MODEL_FAMILY_LABELS_ZH[dcf.model_family]}）
                </div>
                {(dcf.missing_inputs?.length ?? 0) > 0 && (
                  <p className="mt-1 mb-0 text-warn">
                    缺少关键财务输入：
                    {Array.from(
                      new Set(
                        (dcf.missing_inputs ?? []).map(
                          (k) => MISSING_INPUT_LABELS_ZH[k] ?? '关键财报科目',
                        ),
                      ),
                    ).join('、')}
                    （严格遵循缺失不补零原则）。
                  </p>
                )}
              </div>
            )}

            {(dcf.notes?.length ?? 0) > 0 && (
              <div className="rounded-lg border border-border bg-canvas/55 px-3.5 py-2.5 text-xs text-secondary">
                {(dcf.notes ?? []).map((n, idx) => (
                  <p key={idx} className="m-0 leading-relaxed">
                    {n}
                  </p>
                ))}
              </div>
            )}
          </div>

          {/* Right 5 cols: Blume Beta, WACC, Equity Duration & 3x3 Sensitivity Grid */}
          <div className="space-y-4 xl:col-span-5">
            <div className="space-y-3 rounded-xl border border-border bg-surface p-4 text-xs tabular-nums">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-primary">折现率 WACC 与股权久期利率弹性</span>
                <span className="text-muted">{BETA_SOURCE_LABELS_ZH[wd.beta_source]}</span>
              </div>

              <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                  <div className="text-muted">Blume Beta</div>
                  <div className="mt-0.5 font-mono font-semibold text-primary">
                    {wd.beta_blume.toFixed(2)}
                    {isFinNum(wd.beta_raw) ? (
                      <span className="ml-1 font-normal text-muted">（原始 {wd.beta_raw.toFixed(2)}）</span>
                    ) : null}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                  <div className="text-muted">10Y 美债基准</div>
                  <div className="mt-0.5 font-mono font-semibold text-primary">
                    {fmtPctVal(wd.rf_pct, 2)}
                  </div>
                  <div className="text-xs text-muted">{RF_SOURCE_LABELS_ZH[wd.rf_source]}</div>
                </div>
                <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                  <div className="text-muted">{isFinancial ? '股权成本 ke' : '加权折现率 WACC'}</div>
                  <div className="mt-0.5 font-mono font-semibold text-info">
                    {fmtPctVal(wd.wacc_pct, 2)}
                  </div>
                  <div className="text-xs text-muted">永续 g {fmtPctVal(wd.g_term_pct, 2)}</div>
                </div>
                <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                  <div className="text-muted">修正股权久期</div>
                  <div className="mt-0.5 font-mono font-semibold text-primary">
                    {isFinNum(wd.modified_duration_years) ? `${wd.modified_duration_years.toFixed(1)} 年` : '—'}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                  <div className="text-muted">终值现值占比</div>
                  <div className="mt-0.5 font-mono font-semibold text-primary">
                    {fmtPctVal(wd.terminal_value_share_pct, 1)}
                  </div>
                </div>
                <div className="rounded-lg border border-border bg-canvas/60 px-2.5 py-2">
                  <div className="text-muted">利率 ±100bp 冲击</div>
                  <div className="mt-0.5 font-mono font-semibold">
                    <span className="text-neg">{fmtSignedPctVal(wd.rate_shock_plus_100bp_pct, 1)}</span>
                    <span className="mx-1 text-muted">/</span>
                    <span className="text-pos">{fmtSignedPctVal(wd.rate_shock_minus_100bp_pct, 1)}</span>
                  </div>
                </div>
              </div>
            </div>

            {/* 3x3 WACC x Margin/Growth Sensitivity Matrix */}
            {(dcf.sensitivity_grid?.length ?? 0) > 0 && (() => {
              const cleanColAxis = (dcf.sensitivity_col_axis || '稳态指标').replace(/\bg_term\b/g, '').trim() || '永续增速'
              return (
              <div className="space-y-2 rounded-xl border border-border bg-surface p-4 text-xs tabular-nums">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-primary">
                    3×3 折现率 × {cleanColAxis} 敏感度矩阵
                  </span>
                  <span className="text-muted">每股公允价值 ($)</span>
                </div>
                <div className="overflow-x-auto">
                  <table
                    data-testid="dcf-sensitivity-table"
                    className="w-full border-collapse text-xs tabular-nums"
                  >
                    <thead>
                      <tr className="border-b border-border text-muted">
                        <th className="py-1.5 pr-2 text-left font-medium">折现率 \ {cleanColAxis}</th>
                        {(dcf.sensitivity_col_headers ?? []).map((hdr, idx) => (
                          <th key={idx} className="px-2 py-1.5 text-right font-mono font-medium">
                            {hdr}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {(dcf.sensitivity_grid ?? []).map((row, rIdx) => {
                        const cells = [
                          row.low_col_fair_value,
                          row.base_col_fair_value,
                          row.high_col_fair_value,
                        ]
                        return (
                          <tr key={`${row.wacc_label}-${rIdx}`}>
                            <td className="py-2 pr-2 font-mono font-medium text-secondary">
                              {row.wacc_label}
                            </td>
                            {cells.map((val, cIdx) => {
                              const isCenter = rIdx === 1 && cIdx === 1
                              return (
                                <td
                                  key={cIdx}
                                  className={cn(
                                    'px-2 py-2 text-right font-mono',
                                    isCenter
                                      ? 'rounded bg-info/15 font-semibold text-info'
                                      : 'text-primary',
                                  )}
                                >
                                  ${price(val)}
                                </td>
                              )
                            })}
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
              )
            })()}
          </div>
        </div>
      </div>
    </ModuleCard>
  )
}

// ---------------------------------------------------------------------------
// Block 4 — 5Y 历史估值倍数走势 & 近期 SEC 8-K / 新闻催化
// ---------------------------------------------------------------------------

const MULTIPLE_TAB_OPTIONS: ReadonlyArray<{ value: MultipleMetricKey; label: string }> = [
  { value: 'ps', label: 'P/S' },
  { value: 'ev_sales', label: 'EV/Sales' },
  { value: 'pe', label: 'P/E' },
  { value: 'pb', label: 'P/B' },
]

export function HistoryAndCatalystsSection({
  symbol,
  asOf,
  route,
  data,
  historyData,
  historyLoading,
  selectedMetric,
  onSelectMetric,
  onAskCatalystDsh,
}: {
  symbol: string
  asOf: string | null
  route: string
  data: ValuationHarnessResponse
  historyData: ValuationMultipleHistoryResponse | null
  historyLoading: boolean
  selectedMetric: MultipleMetricKey
  onSelectMetric: (next: MultipleMetricKey) => void
  onAskCatalystDsh: (item: NewsBriefItem) => void
}) {
  const isFinancial = data.archetype.archetype === 'FINANCIAL'
  const activeSeriesModel = historyData ? historyData[selectedMetric] : null
  const rawDates = historyData?.dates
  const rawValues = activeSeriesModel?.values

  const financialEvSuppressed =
    isFinancial && (selectedMetric === 'ev_sales' || selectedMetric === 'ps')
  const stats = financialEvSuppressed ? null : (activeSeriesModel?.stats ?? null)

  const chartSeries = useMemo<ChartSeriesConfig[]>(() => {
    const dates = rawDates ?? []
    const values = rawValues ?? []
    if (financialEvSuppressed || dates.length === 0 || values.length === 0) return []
    const pts = dates.map((d, idx) => {
      const v = values[idx]
      return { time: d, value: isFinNum(v) && v > 0 ? v : null }
    })
    if (!pts.some((p) => p.value !== null)) return []
    return [
      {
        id: `hist-${selectedMetric}`,
        label: MULTIPLE_KEY_LABELS_ZH[selectedMetric] ?? selectedMetric.toUpperCase(),
        kind: 'area',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: pts,
        formatValue: (v) => `${v.toFixed(2)}×`,
      },
    ]
  }, [financialEvSuppressed, rawDates, rawValues, selectedMetric])

  const thresholds = useMemo<HorizontalThreshold[]>(() => {
    if (financialEvSuppressed || !stats) return []
    const out: HorizontalThreshold[] = []
    if (isFinNum(stats.median)) {
      out.push({
        key: 'median-5y',
        price: stats.median,
        color: CHART_COLORS.warn,
        glowColor: 'rgba(180, 83, 9, 0.22)',
        dash: [5, 4],
        label: `5Y 中位数 ${stats.median.toFixed(2)}×`,
      })
    }
    if (isFinNum(stats.p80)) {
      out.push({
        key: 'p80-5y',
        price: stats.p80,
        color: CHART_COLORS.neg,
        glowColor: 'rgba(190, 18, 60, 0.18)',
        dash: [3, 4],
        label: `80分位 ${stats.p80.toFixed(2)}×`,
      })
    }
    if (isFinNum(stats.p20)) {
      out.push({
        key: 'p20-5y',
        price: stats.p20,
        color: CHART_COLORS.pos,
        glowColor: 'rgba(4, 120, 87, 0.18)',
        dash: [3, 4],
        label: `20分位 ${stats.p20.toFixed(2)}×`,
      })
    }
    return out
  }, [financialEvSuppressed, stats])

  const shareBasisStatus = historyData?.share_basis?.status
  const shareBasisMeta = shareBasisStatus
    ? SHARE_BASIS_STATUS_META_ZH[shareBasisStatus]
    : null

  const catalysts = data.recent_catalysts ?? []

  return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-12">
      {/* Left 7 cols: 5Y Historical Multiple Band Chart */}
      <ModuleCard
        moduleId={`valuation:history:${symbol}`}
        kind="valuation_multiple_history"
        title="5年历史估值倍数走势"
        subtitle="总额口径严格对齐拆股与季报披露日（支持拖拽平移与滚轮缩放）"
        asOf={asOf}
        route={route}
        symbols={[symbol]}
        className="xl:col-span-7"
        testId="valuation-history-section"
        actions={
          <Segmented<MultipleMetricKey>
            ariaLabel="5年历史估值倍数切换"
            size="xs"
            value={selectedMetric}
            options={MULTIPLE_TAB_OPTIONS}
            onChange={onSelectMetric}
            className="font-mono"
          />
        }
        getContext={() => ({
          symbol,
          metric_zh: MULTIPLE_KEY_LABELS_ZH[selectedMetric] ?? selectedMetric,
          current: stats?.current ?? null,
          median_5y: stats?.median ?? null,
          p20_5y: stats?.p20 ?? null,
          p80_5y: stats?.p80 ?? null,
          percentile_5y: stats?.percentile_5y ?? null,
          independent_quarters: stats?.independent_quarters ?? null,
        })}
      >
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs tabular-nums">
            <div className="flex flex-wrap items-center gap-3 font-mono">
              <span>
                当前 <strong className="text-primary">{fmtMultiple(stats?.current)}</strong>
              </span>
              <span className="text-muted">20分位 {fmtMultiple(stats?.p20)}</span>
              <span className="text-warn">5Y中位 {fmtMultiple(stats?.median)}</span>
              <span className="text-muted">80分位 {fmtMultiple(stats?.p80)}</span>
              <span>
                历史分位{' '}
                <strong className="text-primary">{fmtPctVal(stats?.percentile_5y, 1)}</strong>
              </span>
            </div>
            {shareBasisMeta && (
              <StatusBadge tone={shareBasisMeta.tone}>{shareBasisMeta.label}</StatusBadge>
            )}
          </div>

          <div className="tb-porcelain p-3">
            {historyLoading && !historyData ? (
              <div className="flex h-[260px] items-center justify-center text-xs text-muted">
                正在加载 5 年历史估值序列…
              </div>
            ) : financialEvSuppressed ? (
              <div className="flex h-[260px] flex-col items-center justify-center gap-1.5 px-4 text-center text-xs text-secondary">
                <Info className="h-4 w-4 text-info" aria-hidden="true" />
                <p className="m-0 font-medium text-primary">
                  金融机构不适用 {MULTIPLE_KEY_LABELS_ZH[selectedMetric]} 序列
                </p>
                <p className="m-0 text-muted">
                  银行与保险机构负债属于经营端，请切换至 P/B（市净率）或 P/E（市盈率）查看 5 年估值走廊。
                </p>
              </div>
            ) : (
              <LightweightChartWrapper
                frameless
                series={chartSeries}
                thresholds={thresholds}
                interactive
                height={260}
                paneTitle={`${symbol} · ${MULTIPLE_KEY_LABELS_ZH[selectedMetric] ?? selectedMetric} 5年走廊`}
                emptyMessage="该倍数在近 5 年窗口内缺少足够正分母财报样本"
                testId="valuation-history-chart"
              />
            )}
          </div>
        </div>
      </ModuleCard>

      {/* Right 5 cols: Recent SEC 8-K & News Catalysts Strip (Draggable to DSH) */}
      <ModuleCard
        moduleId={`valuation:catalysts:${symbol}`}
        kind="valuation_recent_catalysts"
        title="近期 SEC 8-K 法定公告与新闻催化"
        subtitle="任意单条公告可直接拖入底部 DSH 胶囊，映射至四大价值驱动"
        asOf={asOf}
        route={route}
        symbols={[symbol]}
        className="xl:col-span-5"
        testId="valuation-catalysts-section"
        actions={<StatusBadge tone="neutral">{catalysts.length} 条记录</StatusBadge>}
        getContext={() => ({
          symbol,
          catalyst_count: catalysts.length,
          latest_title: catalysts[0]?.title ? catalysts[0].title.slice(0, 120) : null,
          latest_source: catalysts[0]?.source_name ?? null,
          latest_date: catalysts[0]?.published_at?.slice(0, 10) ?? null,
        })}
      >
        {catalysts.length === 0 ? (
          <div className="flex min-h-[220px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-border px-4 py-6 text-center text-xs text-muted">
            <Newspaper className="h-5 w-5 text-muted" aria-hidden="true" />
            <p className="m-0">近半年暂无已入库的 SEC 8-K 重大事项或个股新闻简报。</p>
            <p className="m-0">
              可通过命令行按需补拉：<code className="font-mono text-secondary">tb data sync-symbols {symbol} --scopes edgar,news</code>
            </p>
          </div>
        ) : (
          <div className="max-h-[340px] space-y-2.5 overflow-y-auto pr-1">
            {catalysts.map((item) => {
              const isSec8k = (item.source_name ?? '').toUpperCase().includes('8-K')
              const pubDay = item.published_at ? item.published_at.slice(0, 10) : ''
              return (
                <DraggableContextBlock
                  key={item.id}
                  moduleId={`valuation:catalyst:${symbol}:${item.id}`}
                  kind="valuation_catalyst_item"
                  title={`${symbol} 催化：${item.title.slice(0, 80)}`}
                  asOf={pubDay || asOf}
                  route={route}
                  symbols={[symbol]}
                  testId={`valuation-catalyst-item-${item.id}`}
                  getContext={() => ({
                    symbol,
                    source: item.source_name ?? null,
                    catalyst_type_zh: humanizeCatalystType(item.catalyst_type),
                    published_date: pubDay || null,
                    title: item.title.slice(0, 120),
                    summary: item.summary ? item.summary.slice(0, 240) : null,
                  })}
                  className="rounded-xl border border-border bg-surface p-3 text-xs transition-colors hover:border-border-strong"
                >
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span
                        title={DRAG_TOOLTIP}
                        className="inline-flex items-center text-muted"
                      >
                        <GripVertical className="h-3.5 w-3.5" aria-hidden="true" />
                      </span>
                      {isSec8k ? (
                        <StatusBadge tone="info">
                          <FileText className="mr-1 inline h-3 w-3" aria-hidden="true" />
                          SEC 8-K 法定披露
                        </StatusBadge>
                      ) : (
                        <StatusBadge tone="neutral">
                          {humanizeCatalystType(item.catalyst_type)}
                        </StatusBadge>
                      )}
                      {item.source_name && !isSec8k && (
                        <span className="text-muted">{item.source_name}</span>
                      )}
                    </div>
                    <span className="font-mono text-xs text-muted">{pubDay}</span>
                  </div>

                  <div className="mt-1.5 font-semibold text-primary">{item.title}</div>
                  {item.summary && (
                    <p className="mt-1 mb-0 leading-relaxed text-secondary">{item.summary}</p>
                  )}

                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    {isSafeHttpsUrl(item.source_url) ? (
                      <a
                        href={item.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-xs text-info hover:underline"
                      >
                        <span>查看原始披露</span>
                        <ExternalLink className="h-3 w-3" aria-hidden="true" />
                      </a>
                    ) : (
                      <span />
                    )}
                    <button
                      type="button"
                      onClick={() => onAskCatalystDsh(item)}
                      className="inline-flex items-center gap-1 rounded-md border border-info/30 bg-info/[0.08] px-2 py-0.5 text-xs font-medium text-info transition-colors hover:bg-info/15 hover:text-primary"
                    >
                      <Sparkles className="h-3 w-3" aria-hidden="true" />
                      <span>四驱动解读</span>
                    </button>
                  </div>
                </DraggableContextBlock>
              )
            })}
          </div>
        )}
      </ModuleCard>
    </div>
  )
}
