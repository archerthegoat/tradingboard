import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowUpRight,
  Bell,
  BookOpen,
  CheckCircle2,
  HelpCircle,
  Layers,
  Newspaper,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Target,
  X,
} from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type EvaluatedWatchlistTriggerModel,
  type MomentumScreen,
  momentumQuery,
  type MultipleMetricKey,
  type QuarterQuality,
  type QuickFactActiveDossierSummaryModel,
  type QuickFactCheckupChipModel,
  type QuickFactPeerModel,
  type QuickFactPendingDossierReviewModel,
  type QuickFactResponse,
  type QuickFactSectorPlaybookSummaryModel,
  type QuickFactValuationBandModel,
  quickFactQuery,
  type ValuationScreen,
  valuationQuery,
} from '@/api/queries'
import { useAiWorkspace, useReportAiContext } from '@/components/AiWorkspaceContext'
import {
  DataTable,
  type DataTableColumn,
  StatusBadge,
  type ObsidianBadgeTone,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { changeColor, percent, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'
import {
  CATALYST_LABELS,
  fmtBillions,
  fmtMult as fmtMultFixed,
  isSafeHttpsUrl,
  type ValuationRowV7,
} from '@/pages/valuation/helpers'
import { MultipleHistoryChart } from '@/pages/valuation/MultipleHistoryChart'
import { QuarterlyQualityBars } from '@/pages/valuation/QuarterlyQualityBars'

type InspectorTab = 'overview' | 'valuation' | 'research'

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const isFin = (v: number | null | undefined): v is number => typeof v === 'number' && Number.isFinite(v)
const fmtPct = (v: number | null | undefined, d = 1, signed = false) =>
  !isFin(v) ? '—' : `${signed && v > 0 ? '+' : ''}${v.toFixed(d)}%`
const fmtMult = (v: number | null | undefined, metric?: string) => {
  if (!isFin(v)) return '—'
  const lower = (metric ?? '').toLowerCase()
  return `${v.toFixed(lower.includes('pb') || lower.includes('ps') || lower.includes('ev') ? 2 : 1)}x`
}

const BAND_LABEL: Record<string, string> = {
  pe: 'PE',
  pb: 'PB',
  ps: 'PS',
  ev_sales: 'EV/Sales',
  normalized_pe: 'Norm PE',
}

function formatBandMetric(metric: string): string {
  const key = metric.trim().toLowerCase()
  return BAND_LABEL[key] ?? metric.toUpperCase()
}

function resolveDefaultMultipleMetric(fact: QuickFactResponse | null): MultipleMetricKey {
  const rule = (fact?.primary_multiple_rule ?? fact?.valuation_band?.metric ?? 'pe').trim().toLowerCase()
  if (rule === 'pb') return 'pb'
  if (rule === 'ps') return 'ps'
  if (rule.includes('ev') || rule.includes('sales')) return 'ev_sales'
  return 'pe'
}

const KIND_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  stock: { label: '个股', tone: 'pos' },
  etf: { label: 'ETF', tone: 'info' },
  basket: { label: '自建篮子', tone: 'neutral' },
  theme_basket: { label: '自建篮子', tone: 'neutral' },
  index: { label: '指数', tone: 'warn' },
}

const BUCKET_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  plan: { label: 'Plan 清单', tone: 'warn' },
  portfolio: { label: 'Portfolio 跟踪', tone: 'info' },
  watch: { label: '观察池', tone: 'neutral' },
}

const CHIP_META: Record<QuickFactCheckupChipModel['status'], { tone: StatusBadgeTone; label: string }> = {
  pass: { tone: 'pos', label: '通过' },
  warn: { tone: 'warn', label: '需警惕' },
  na: { tone: 'neutral', label: 'N/A' },
}

const TRIGGER_METRIC_LABELS: Record<string, string> = {
  price: '现价',
  pe_pct_5y: '5Y PE 分位',
  ev_sales: 'EV/Sales',
  pb_now: 'PB',
  eps_rev_90d: '90d EPS 修正',
  days_to_earnings: '财报倒计时',
  ma200_pct: '距 200DMA',
  dd_52w_pct: '52W 回撤',
  ret_1d_pct: '单日涨跌',
}

const TRIGGER_OP_SYMBOLS: Record<string, string> = { lt: '<', le: '≤', gt: '>', ge: '≥' }

function formatV8TriggerValue(metric: string, val: number | null | undefined): string {
  if (!isFin(val)) return 'N/A'
  if (metric === 'price') return `$${price(val)}`
  if (metric === 'pe_pct_5y') return `${val.toFixed(0)}%`
  if (metric === 'eps_rev_90d' || metric === 'ma200_pct' || metric === 'dd_52w_pct' || metric === 'ret_1d_pct') {
    return fmtPct(val, 1, true)
  }
  if (metric === 'ev_sales' || metric === 'pb_now') return `${val.toFixed(2)}x`
  if (metric === 'days_to_earnings') return `${Math.round(val)}天`
  return val.toFixed(2)
}

function formatV8TriggerRule(t: Pick<EvaluatedWatchlistTriggerModel, 'metric' | 'op' | 'value'>): string {
  const mLabel = TRIGGER_METRIC_LABELS[t.metric] ?? t.metric
  const opSym = TRIGGER_OP_SYMBOLS[t.op] ?? t.op
  return `${mLabel} ${opSym} ${formatV8TriggerValue(t.metric, t.value)}`
}

type AlertPreset = {
  key: string
  label: string
  stockOnly?: boolean
  buildPrompt: (symbol: string) => string
}

const ALERT_PRESETS: readonly AlertPreset[] = [
  {
    key: 'pe_p20',
    label: '5Y 低估 ≤P20',
    stockOnly: true,
    buildPrompt: (sym) =>
      `/alert ${sym} 新增 5Y 历史估值低位提醒：pe_pct_5y <= 20（5Y 低估 ≤P20）`,
  },
  {
    key: 'ma200_break',
    label: '跌破 200DMA',
    buildPrompt: (sym) =>
      `/alert ${sym} 新增长期趋势提醒：ma200_pct <= 0（跌破 200DMA）`,
  },
  {
    key: 'earnings_5d',
    label: '财报前 5 天',
    stockOnly: true,
    buildPrompt: (sym) =>
      `/alert ${sym} 新增财报窗口提醒：days_to_earnings <= 5（财报前 5 天）`,
  },
  {
    key: 'dd52w_15',
    label: '52W 回撤 ≥15%',
    buildPrompt: (sym) =>
      `/alert ${sym} 新增回撤监控提醒：dd_52w_pct <= -15（52W 回撤 ≥15%）`,
  },
]

function buildBandGeometry(band: QuickFactValuationBandModel) {
  const { current, p20, p50, p80 } = band
  if (p20 == null || p50 == null || p80 == null || p80 <= p20) return null
  const pts = [p20, p50, p80, ...(isFin(current) ? [current] : [])]
  const lo = Math.min(...pts) * 0.9
  const span = Math.max(1e-6, Math.max(...pts) * 1.1 - lo)
  const pct = (v: number) => clamp(((v - lo) / span) * 100, 2, 98)
  return {
    p20Pct: pct(p20),
    p50Pct: pct(p50),
    p80Pct: pct(p80),
    currPct: isFin(current) ? pct(current) : null,
  }
}

function buildDumbbellGeometry(params: {
  bear?: number | null
  base?: number | null
  bull?: number | null
  oldBase?: number | null
  currentPrice?: number | null
}) {
  const pts = [params.bear, params.base, params.bull, params.oldBase, params.currentPrice].filter(isFin)
  if (pts.length < 2) return null
  const rawLo = Math.min(...pts)
  const rawHi = Math.max(...pts)
  const margin = Math.max((rawHi - rawLo) * 0.14, rawLo * 0.05, 1)
  const lo = Math.max(0, rawLo - margin)
  const span = Math.max(1e-6, rawHi + margin - lo)
  const pct = (v: number | null | undefined) => (isFin(v) ? clamp(((v - lo) / span) * 100, 2, 98) : null)
  return {
    bearPct: pct(params.bear),
    basePct: pct(params.base),
    bullPct: pct(params.bull),
    oldBasePct: pct(params.oldBase),
    currPct: pct(params.currentPrice),
  }
}

function extractStringList(obj: Record<string, unknown> | null | undefined, keys: readonly string[]): string[] {
  if (!obj) return []
  const out: string[] = []
  for (const key of keys) {
    const val = obj[key]
    if (typeof val === 'string' && val.trim()) {
      out.push(val.trim())
    } else if (Array.isArray(val)) {
      for (const item of val) {
        if (typeof item === 'string' && item.trim()) {
          out.push(item.trim())
        } else if (item && typeof item === 'object') {
          const rec = item as Record<string, unknown>
          const txt =
            (typeof rec.point === 'string' && rec.point.trim()) ||
            (typeof rec.challenge === 'string' && rec.challenge.trim()) ||
            (typeof rec.summary === 'string' && rec.summary.trim()) ||
            (typeof rec.title === 'string' && rec.title.trim()) ||
            (typeof rec.detail === 'string' && rec.detail.trim()) ||
            ''
          if (txt) out.push(txt)
        }
      }
    }
  }
  return Array.from(new Set(out))
}

function formatProofItem(item: unknown): string | null {
  if (typeof item === 'string' && item.trim()) return item.trim()
  if (item && typeof item === 'object') {
    const rec = item as Record<string, unknown>
    const label = typeof rec.name === 'string' ? rec.name : typeof rec.label === 'string' ? rec.label : ''
    const detail =
      typeof rec.detail === 'string'
        ? rec.detail
        : typeof rec.metric === 'string'
          ? rec.metric
          : typeof rec.summary === 'string'
            ? rec.summary
            : ''
    if (label && detail) return `${label}：${detail}`
    return (label || detail).trim() || null
  }
  return null
}

function buildCachedFallback(
  symbol: string | null,
  valData: ValuationScreen | undefined,
  momData: MomentumScreen | undefined,
): QuickFactResponse | null {
  if (!symbol) return null
  const upper = symbol.toUpperCase()
  const valRow = valData?.rows.find((r) => r.symbol.toUpperCase() === upper)
  const momRow = momData?.candidates.find((c) => c.symbol.toUpperCase() === upper)
  if (!valRow && !momRow) return null

  const closePrice = valRow?.price ?? momRow?.close ?? null
  const ema20 = momRow?.ema20 ?? null
  const ma200 = momRow?.ma200 ?? null
  const primaryBand = valRow?.price_bands?.bands?.find((b) => b.is_primary && !b.suppressed) ?? null
  const valuationBand: QuickFactValuationBandModel | null =
    primaryBand?.p20_multiple != null && primaryBand.median_multiple != null && primaryBand.p80_multiple != null
      ? {
          metric: BAND_LABEL[primaryBand.metric] ?? 'PE',
          current: primaryBand.current_multiple,
          p20: primaryBand.p20_multiple,
          p50: primaryBand.median_multiple,
          p80: primaryBand.p80_multiple,
          band_pct: primaryBand.percentile_5y,
        }
      : valRow?.active_model === 'growth' &&
          valRow.pe_5y?.p20 != null &&
          valRow.pe_5y.median != null &&
          valRow.pe_5y.p80 != null
        ? {
            metric: 'PE',
            current: valRow.pe_5y.current,
            p20: valRow.pe_5y.p20,
            p50: valRow.pe_5y.median,
            p80: valRow.pe_5y.p80,
            band_pct: valRow.pe_5y.percentile_5y,
          }
        : null

  return {
    symbol: upper,
    name: valRow?.name ?? null,
    kind: 'stock',
    list_bucket: valRow?.list_bucket ?? null,
    primary_multiple_rule: valRow?.primary_multiple_rule ?? null,
    as_of: valRow?.as_of ?? momRow?.as_of ?? null,
    price: closePrice,
    ret_1d_pct: null,
    ret_1m_pct: null,
    ret_3m_pct: null,
    sector_etf: valRow?.sector_context?.sector_etf ?? momRow?.primary_sector ?? null,
    technicals: {
      ema20,
      ma50: null,
      ma200,
      ma200_pct: isFin(closePrice) && isFin(ma200) && ma200 > 0 ? (closePrice / ma200 - 1) * 100 : null,
      atr14_pct: momRow?.atr14_pct ?? null,
      dd_52w_pct: null,
      vs_ema20_pct: isFin(closePrice) && isFin(ema20) && ema20 > 0 ? (closePrice / ema20 - 1) * 100 : null,
    },
    earnings_countdown_days: valRow?.days_to_earnings ?? momRow?.days_to_earnings ?? null,
    has_dossier: false,
    checkup_chips: [],
    valuation_band: valuationBand,
    reverse_dcf: valRow?.reverse_dcf_range?.eligible
      ? {
          implied_growth_pct: valRow.reverse_dcf_range.base_implied_growth_pct,
          rev_cagr_3y_pct: valRow.reverse_dcf_range.revenue_cagr_3y_pct,
        }
      : null,
    auto_peers: [],
    active_triggers: valRow?.active_triggers ?? [],
    recent_briefs: valRow?.recent_briefs ?? [],
    active_dossier_summary: null,
    pending_dossier_review: null,
    sector_playbook_summary: null,
  }
}

const QUARTER_COLS: readonly DataTableColumn<QuarterQuality>[] = [
  {
    id: 'date',
    header: '季度',
    render: (q) => (
      <span className="font-mono text-secondary">
        {q.date} {q.period ?? ''}
      </span>
    ),
  },
  {
    id: 'rev',
    header: '营收 (YoY)',
    numeric: true,
    render: (q) => (
      <span className="whitespace-nowrap text-primary">
        {fmtBillions(q.revenue)}{' '}
        {q.revenue_yoy_pct != null && <span className="text-muted">({percent(q.revenue_yoy_pct)})</span>}
      </span>
    ),
  },
  { id: 'gm', header: '毛利率', numeric: true, render: (q) => fmtPct(q.gross_margin_pct, 1) },
  { id: 'cfo', header: '经营现金流', numeric: true, render: (q) => fmtBillions(q.operating_cash_flow) },
  { id: 'ni', header: '净利润', numeric: true, render: (q) => fmtBillions(q.net_income) },
  { id: 'ratio', header: 'CFO/净利', numeric: true, render: (q) => fmtMultFixed(q.cfo_to_net_income, 2) },
]

function FairValueDumbbell({
  bear,
  base,
  bull,
  oldBase,
  currentPrice,
  ariaLabel,
}: {
  bear?: number | null
  base?: number | null
  bull?: number | null
  oldBase?: number | null
  currentPrice?: number | null
  ariaLabel: string
}) {
  const geom = buildDumbbellGeometry({ bear, base, bull, oldBase, currentPrice })
  if (!geom) return null
  const rangeLeft = geom.bearPct ?? geom.basePct ?? 10
  const rangeRight = geom.bullPct ?? geom.basePct ?? 90
  return (
    <div aria-label={ariaLabel} className="space-y-2 tabular-nums">
      <div className="grid grid-cols-3 gap-2 font-mono text-xs">
        <div>
          <div className="font-sans text-muted">Bear 悲观</div>
          <div className="font-semibold text-neg">{isFin(bear) ? `$${price(bear)}` : '—'}</div>
        </div>
        <div className="text-center">
          <div className="font-sans text-muted">Base 基准</div>
          <div className="font-semibold text-primary">{isFin(base) ? `$${price(base)}` : '—'}</div>
        </div>
        <div className="text-right">
          <div className="font-sans text-muted">Bull 乐观</div>
          <div className="font-semibold text-pos">{isFin(bull) ? `$${price(bull)}` : '—'}</div>
        </div>
      </div>
      <div className="relative flex h-6 items-center">
        <div className="h-1.5 w-full rounded-full bg-canvas" />
        <div
          className="absolute h-2 rounded-full bg-accent-violet/30 ring-1 ring-accent-violet/45"
          style={{
            left: `${Math.min(rangeLeft, rangeRight)}%`,
            width: `${Math.max(4, Math.abs(rangeRight - rangeLeft))}%`,
          }}
        />
        {geom.oldBasePct != null && (
          <div
            title={`旧基准 $${price(oldBase)}`}
            className="absolute h-3 w-3 -translate-x-1/2 rounded-full border border-dashed border-secondary bg-surface"
            style={{ left: `${geom.oldBasePct}%` }}
          />
        )}
        {geom.basePct != null && (
          <div
            title={`Base 目标 $${price(base)}`}
            className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-accent-violet bg-elevated"
            style={{ left: `${geom.basePct}%` }}
          />
        )}
        {geom.currPct != null && (
          <div
            data-testid="dossier-current-price-marker"
            title={`现价 $${price(currentPrice)}`}
            className="absolute h-4 w-[2.5px] -translate-x-1/2 rounded bg-info"
            style={{ left: `${geom.currPct}%` }}
          />
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-[2.5px] rounded bg-info" aria-hidden="true" />
          <span>现价 {isFin(currentPrice) ? `$${price(currentPrice)}` : '—'}</span>
        </span>
        {isFin(oldBase) && (
          <span className="inline-flex items-center gap-1.5 font-mono">
            <span className="h-2.5 w-2.5 rounded-full border border-dashed border-secondary" aria-hidden="true" />
            <span>旧 Base ${price(oldBase)}</span>
          </span>
        )}
      </div>
    </div>
  )
}

function parseFiniteNumber(raw: unknown): number | null {
  if (typeof raw === 'number' && Number.isFinite(raw)) return raw
  if (typeof raw === 'string') {
    const cleaned = raw.trim().replace(/^\$/, '').replace(/,/g, '')
    if (/^-?\d+(?:\.\d+)?$/.test(cleaned)) {
      const n = Number(cleaned)
      return Number.isFinite(n) ? n : null
    }
  }
  return null
}

function extractTargetFromDelta(
  delta: Record<string, unknown> | null | undefined,
  flatKeys: readonly string[],
  nestedGroups: readonly string[],
  nestedKeys: readonly string[],
): number | null {
  if (!delta) return null
  for (const key of flatKeys) {
    const n = parseFiniteNumber(delta[key])
    if (n != null) return n
  }
  for (const groupKey of nestedGroups) {
    const grp = delta[groupKey]
    if (!grp || typeof grp !== 'object' || Array.isArray(grp)) continue
    const rec = grp as Record<string, unknown>
    for (const nk of nestedKeys) {
      const n = parseFiniteNumber(rec[nk])
      if (n != null) return n
    }
  }
  return null
}

function PendingReviewSection({
  symbol,
  review,
  fallbackPrice,
  fallbackOldBase,
  onOpenCopilot,
}: {
  symbol: string
  review: QuickFactPendingDossierReviewModel
  fallbackPrice: number | null | undefined
  fallbackOldBase?: number | null
  onOpenCopilot: (prompt: string) => void
}) {
  const currPrice = review.current_price ?? fallbackPrice ?? null
  const oldBase =
    (isFin(review.old_base_target) ? review.old_base_target : null) ??
    extractTargetFromDelta(
      review.delta_summary,
      [
        'old_base',
        'old_base_target',
        'previous_base',
        'previous_base_target',
        'prior_base',
        'prior_base_target',
        'prev_base',
        'prev_base_target',
      ],
      ['old_targets', 'previous_targets', 'prior_targets'],
      ['base', 'base_target', 'target_price'],
    ) ??
    (isFin(fallbackOldBase) ? fallbackOldBase : null)
  const newBase =
    (isFin(review.new_base_target) ? review.new_base_target : null) ??
    extractTargetFromDelta(
      review.delta_summary,
      ['new_base', 'new_base_target', 'base_target', 'base', 'proposed_base', 'proposed_base_target'],
      ['new_targets', 'proposed_targets', 'targets'],
      ['base', 'base_target', 'target_price'],
    )
  const bearTarget =
    (isFin(review.bear_target) ? review.bear_target : null) ??
    extractTargetFromDelta(
      review.delta_summary,
      ['new_bear', 'new_bear_target', 'bear_target', 'bear'],
      ['new_targets', 'proposed_targets', 'targets'],
      ['bear', 'bear_target', 'target_price'],
    )
  const bullTarget =
    (isFin(review.bull_target) ? review.bull_target : null) ??
    extractTargetFromDelta(
      review.delta_summary,
      ['new_bull', 'new_bull_target', 'bull_target', 'bull'],
      ['new_targets', 'proposed_targets', 'targets'],
      ['bull', 'bull_target', 'target_price'],
    )
  const deltaPct =
    isFin(oldBase) && oldBase > 0 && isFin(newBase)
      ? ((newBase - oldBase) / oldBase) * 100
      : extractTargetFromDelta(review.delta_summary, ['base_delta_pct', 'delta_pct'], [], [])
  const deltaPoints = extractStringList(review.delta_summary, [
    'summary',
    'headline',
    'reason',
    'reasons',
    'changed_assumptions',
    'key_change',
    'key_changes',
    'key_driver',
    'highlights',
  ])
  const criticChallenges = extractStringList(review.critic, [
    'challenges',
    'risks',
    'red_flags',
    'objections',
    'concerns',
    'counter_arguments',
  ])
  const criticVerdict =
    review.critic && typeof review.critic.verdict === 'string' ? review.critic.verdict.trim() : null

  return (
    <section
      aria-label="待审增量重估卡片"
      data-testid="pending-dossier-review-card"
      data-tone="violet"
      className="tb-plate tb-glow-stress flex flex-col gap-3 p-4 text-xs"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusBadge tone="violet">待人工二次复审 · v{review.version}</StatusBadge>
            {criticVerdict && <StatusBadge tone="warn">Critic: {criticVerdict}</StatusBadge>}
          </div>
          <h3 className="text-body font-semibold text-primary">
            {review.title ?? `${symbol} 增量重估草案`}
          </h3>
        </div>
        <span className="font-mono text-xs text-muted tabular-nums">{review.updated_at.slice(0, 16)}</span>
      </div>

      {review.trigger_reason && (
        <div className="rounded-md border border-border bg-canvas/85 px-3 py-2 text-xs text-secondary">
          <span className="font-medium text-primary">触发重估原因：</span>
          <span>{review.trigger_reason}</span>
        </div>
      )}

      <div className="rounded-md border border-border bg-canvas/80 p-3 tabular-nums">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <span className="font-medium text-secondary">旧基准 vs 新草案估值锚</span>
          <div className="flex items-center gap-2 font-mono text-xs">
            <span className="text-muted">
              Base {isFin(oldBase) ? `$${price(oldBase)}` : '—'} →{' '}
              <strong className="text-primary">
                {isFin(newBase) ? `$${price(newBase)}` : '—'}
              </strong>
            </span>
            {deltaPct != null && (
              <StatusBadge tone={deltaPct > 0 ? 'pos' : deltaPct < 0 ? 'neg' : 'neutral'}>
                {fmtPct(deltaPct, 1, true)}
              </StatusBadge>
            )}
          </div>
        </div>
        <FairValueDumbbell
          ariaLabel="待审重估区间对照"
          bear={bearTarget}
          base={newBase}
          bull={bullTarget}
          oldBase={oldBase}
          currentPrice={currPrice}
        />
      </div>

      {deltaPoints.length > 0 && (
        <div className="space-y-1">
          <div className="font-medium text-secondary">假设变动摘要</div>
          <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed text-primary">
            {deltaPoints.slice(0, 4).map((pt, idx) => (
              <li key={`dp-${idx}`}>{pt}</li>
            ))}
          </ul>
        </div>
      )}

      {(review.critic_summary || criticChallenges.length > 0) && (
        <div className="space-y-1.5 rounded-md border border-amber-500/30 bg-amber-500/[0.07] p-3">
          <div className="inline-flex items-center gap-1.5 font-medium text-warn">
            <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
            <span>独立 Critic 质疑与证伪点</span>
          </div>
          {review.critic_summary && (
            <p className="leading-relaxed text-secondary">{review.critic_summary}</p>
          )}
          {criticChallenges.length > 0 && (
            <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed text-secondary">
              {criticChallenges.slice(0, 4).map((ch, idx) => (
                <li key={`cr-${idx}`}>{ch}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2 pt-1">
        <button
          type="button"
          onClick={() =>
            onOpenCopilot(
              `请发起确认提案，采纳 ${symbol} v${review.version} 待审研报作为最新 active 基准档案（action=approve）。`,
            )
          }
          className="inline-flex h-8 items-center gap-1 rounded-md border border-emerald-400/40 bg-emerald-500/14 px-3 text-xs font-medium text-pos transition-colors hover:bg-emerald-500/24"
        >
          <span>✅ 采纳为新基准</span>
        </button>
        <button
          type="button"
          onClick={() =>
            onOpenCopilot(
              `/research ${symbol} 打回 v${review.version} 待审草案并按我的补充意见重新测算：`,
            )
          }
          className="inline-flex h-8 items-center gap-1 rounded-md border border-amber-400/40 bg-amber-500/12 px-3 text-xs font-medium text-warn transition-colors hover:bg-amber-500/22"
        >
          <span>↩️ 附意见打回重算</span>
        </button>
        <button
          type="button"
          onClick={() =>
            onOpenCopilot(
              `请发起确认提案，将 ${symbol} v${review.version} 待审重估标记为 rejected（忽略本次噪音，保留现有基准档案）。`,
            )
          }
          className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-secondary transition-colors hover:bg-hover hover:text-primary"
        >
          <span>⏸ 忽略噪音</span>
        </button>
      </div>
    </section>
  )
}

function ActiveDossierSection({
  dossier,
  currentPrice,
}: {
  dossier: QuickFactActiveDossierSummaryModel
  currentPrice: number | null | undefined
}) {
  const hash = dossier.tb_data_hash?.trim() || null
  return (
    <section aria-label="当前基准买方研报" className="tb-plate flex flex-col gap-3 p-4 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusBadge tone="info">基准研报 · v{dossier.version}</StatusBadge>
            <StatusBadge tone="neutral">{dossier.method}</StatusBadge>
            {hash && (
              <StatusBadge tone="pos" title={`dossier/1 事实锚定哈希 ${hash}`}>
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                <span data-grounding-seal="verified">事实已锚定 · #{hash.slice(0, 8)}</span>
              </StatusBadge>
            )}
          </div>
          <h3 className="text-body font-semibold text-primary">{dossier.title}</h3>
        </div>
        {isFin(dossier.base_upside_pct) && (
          <StatusBadge tone={dossier.base_upside_pct >= 0 ? 'pos' : 'neg'}>
            Base 空间 {fmtPct(dossier.base_upside_pct, 1, true)}
          </StatusBadge>
        )}
      </div>

      {dossier.thesis_headline && (
        <p className="leading-relaxed text-secondary">{dossier.thesis_headline}</p>
      )}

      <div className="rounded-md border border-border bg-canvas/80 p-3">
        <FairValueDumbbell
          ariaLabel="基准研报情景目标价区间"
          bear={dossier.bear_target}
          base={dossier.base_target}
          bull={dossier.bull_target}
          currentPrice={currentPrice}
        />
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted tabular-nums">
        <span>研究基准日 {dossier.research_as_of}</span>
        {dossier.review_by && <span>复审期限 {dossier.review_by}</span>}
        {dossier.source_label && <span>来源 {dossier.source_label}</span>}
      </div>
    </section>
  )
}

function SectorPlaybookSection({
  playbook,
  onSelectSymbol,
}: {
  playbook: QuickFactSectorPlaybookSummaryModel
  onSelectSymbol?: (symbol: string) => void
}) {
  const statusTone: ObsidianBadgeTone =
    playbook.status === 'active' ? 'pos' : playbook.status === 'pending_review' ? 'warn' : 'neutral'
  const proofs = (playbook.three_proofs ?? [])
    .map(formatProofItem)
    .filter((x): x is string => Boolean(x))
  const drivers = playbook.secondary_drivers ?? []
  const peers = playbook.peer_symbols ?? []

  return (
    <section aria-label="所属行业研究手册" className="tb-plate flex flex-col gap-3 p-4 text-xs">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="inline-flex items-center gap-1 font-medium text-info">
              <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
              <span>行业 Playbook</span>
            </span>
            <StatusBadge tone={statusTone}>{playbook.status}</StatusBadge>
            <span className="font-mono text-muted">
              {playbook.sector_key} · v{playbook.version}
            </span>
          </div>
          <h3 className="text-body font-semibold text-primary">{playbook.title}</h3>
        </div>
        <StatusBadge tone="neutral">主锚 {playbook.primary_multiple}</StatusBadge>
      </div>

      {playbook.thesis_excerpt && (
        <p className="leading-relaxed text-secondary">{playbook.thesis_excerpt}</p>
      )}

      {drivers.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-muted">核心驱动：</span>
          {drivers.map((d) => (
            <span key={d} className="rounded border border-border bg-canvas px-2 py-0.5 text-xs text-primary">
              {d}
            </span>
          ))}
        </div>
      )}

      {proofs.length > 0 && (
        <div className="space-y-1 rounded-md border border-border bg-canvas/75 p-2.5">
          <div className="font-medium text-secondary">三证框架</div>
          <ul className="list-disc space-y-1 pl-4 text-xs leading-relaxed text-secondary">
            {proofs.slice(0, 4).map((p, idx) => (
              <li key={`pf-${idx}`}>{p}</li>
            ))}
          </ul>
        </div>
      )}

      {peers.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-muted">行业可比：</span>
          {peers.map((pSym) => (
            <button
              key={pSym}
              type="button"
              onClick={() => onSelectSymbol?.(pSym)}
              className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs text-info transition-colors hover:bg-hover"
            >
              {pSym}
            </button>
          ))}
        </div>
      )}
    </section>
  )
}

const QUICK_FACT_ESC_PRIORITY = ESC_PRIORITY.INSPECTOR + 15

/**
 * Global Ticker Inspector Drawer (v8.0).
 * Wide Obsidian slide-over (`max-w-2xl`) replacing retired `/valuation` workbench with 3 tabs:
 * 1. `速览与提醒` (Hero price, technicals, checkups, triggers + 4 1-Click Copilot preset pills, GrokBot news)
 * 2. `5Y 估值河流 & 4Q 财报` (Lazy MultipleHistoryChart + QuarterlyQualityBars + Auto-Peers table)
 * 3. `AI 买方研报 & 重估` (Sector Playbook + Active Dossier dumbbell + 1-Screen Secondary Review Card)
 */
export function QuickFactDrawer({
  symbol,
  onSelectSymbol,
  onAskCopilot,
  onClose,
  docked = false,
}: {
  symbol: string | null
  onSelectSymbol?: (symbol: string) => void
  onAskCopilot?: (symbol: string, prompt?: string) => void
  onClose: () => void
  docked?: boolean
}) {
  useEscHandler(QUICK_FACT_ESC_PRIORITY, symbol != null && !docked, onClose)
  useReportAiContext({ focusSymbol: symbol }, Boolean(symbol))

  const { openCopilot } = useAiWorkspace()
  const queryClient = useQueryClient()
  const [activeTab, setActiveTab] = useState<InspectorTab>('overview')

  const upperSymbol = symbol ? symbol.trim().toUpperCase() : null
  const q = useQuery({ ...quickFactQuery(upperSymbol ?? ''), enabled: Boolean(upperSymbol) })
  const cachedFallback = useMemo(
    () =>
      buildCachedFallback(
        upperSymbol,
        queryClient.getQueryData<ValuationScreen>(valuationQuery().queryKey),
        queryClient.getQueryData<MomentumScreen>(momentumQuery.queryKey),
      ),
    [queryClient, upperSymbol],
  )

  const liveFact =
    q.data && upperSymbol && q.data.symbol.toUpperCase() === upperSymbol ? q.data : null
  const isSymbolSwitching = Boolean(
    upperSymbol && q.isFetching && q.data?.symbol?.toUpperCase() !== upperSymbol,
  )
  const fact = liveFact ?? cachedFallback
  const isStockLike = (fact?.kind ?? 'stock').toLowerCase() === 'stock'

  // Lazy load single-symbol valuation row ONLY when Tab 2 (`valuation`) is active for stock-like tickers.
  const tab2ValuationQuery = useQuery({
    ...valuationQuery(symbol ?? undefined),
    enabled: Boolean(symbol) && activeTab === 'valuation' && isStockLike,
  })
  const tab2Row = useMemo<ValuationRowV7 | undefined>(() => {
    if (!symbol || !tab2ValuationQuery.data?.rows) return undefined
    const upper = symbol.toUpperCase()
    return tab2ValuationQuery.data.rows.find((r) => r.symbol.toUpperCase() === upper) as ValuationRowV7 | undefined
  }, [symbol, tab2ValuationQuery.data])

  const peerColumns = useMemo<readonly DataTableColumn<QuickFactPeerModel>[]>(
    () => [
      {
        id: 'symbol',
        header: '同业标的',
        render: (p) => (
          <div className="flex flex-col">
            <span className="font-mono font-semibold text-primary">{p.symbol}</span>
            {p.name && <span className="max-w-[180px] truncate text-xs text-muted">{p.name}</span>}
          </div>
        ),
      },
      {
        id: 'price',
        header: '现价',
        numeric: true,
        render: (p) => <span className="text-primary">{isFin(p.price) ? `$${price(p.price)}` : '—'}</span>,
      },
      {
        id: 'ret_1m',
        header: '1M%',
        numeric: true,
        render: (p) => <span className={changeColor(p.ret_1m_pct)}>{fmtPct(p.ret_1m_pct, 1, true)}</span>,
      },
      {
        id: 'pe',
        header: 'PE',
        numeric: true,
        render: (p) => <span className="text-secondary">{fmtMult(p.pe, 'pe')}</span>,
      },
      {
        id: 'ev_sales',
        header: 'EV/Sales',
        numeric: true,
        render: (p) => <span className="text-secondary">{fmtMult(p.ev_sales, 'ev_sales')}</span>,
      },
    ],
    [],
  )

  if (!symbol || !upperSymbol) return null

  const activeSymbol = upperSymbol
  const isLiveLoaded = liveFact != null
  const isLiveLoading = q.isPending || isSymbolSwitching
  const isCached = !isLiveLoaded && cachedFallback != null
  const liveErr = q.error instanceof Error ? q.error.message : '实时速览读取失败'
  const kind = fact ? (KIND_META[(fact.kind ?? 'stock').toLowerCase()] ?? KIND_META.stock!) : null
  const bucketMeta = fact?.list_bucket ? BUCKET_META[fact.list_bucket] ?? null : null
  const visibleAlertPresets = isStockLike ? ALERT_PRESETS : ALERT_PRESETS.filter((p) => !p.stockOnly)
  const tech = fact?.technicals
  const checkupChips = fact?.checkup_chips ?? []
  const valBand = fact?.valuation_band ?? null
  const bandGeom = valBand ? buildBandGeometry(valBand) : null
  const rdcf = fact?.reverse_dcf ?? null
  const rdcfGap =
    rdcf?.implied_growth_pct != null && rdcf.rev_cagr_3y_pct != null
      ? rdcf.implied_growth_pct - rdcf.rev_cagr_3y_pct
      : null
  const autoPeers = fact?.auto_peers ?? []
  const triggers = fact?.active_triggers ?? []
  const firedTriggerCount = triggers.filter((t) => t.triggered).length
  const briefs = fact?.recent_briefs ?? []
  const earningsDays = fact?.earnings_countdown_days ?? null
  const activeDossier = fact?.active_dossier_summary ?? null
  const pendingReview = fact?.pending_dossier_review ?? null
  const sectorPlaybook = fact?.sector_playbook_summary ?? null

  const techItems = [
    {
      label: '20EMA',
      val: price(tech?.ema20),
      sub: fmtPct(tech?.vs_ema20_pct, 1, true),
      subCls: changeColor(tech?.vs_ema20_pct),
    },
    { label: '50MA', val: price(tech?.ma50), sub: '中期均线', subCls: 'text-muted' },
    {
      label: '200DMA',
      val: price(tech?.ma200),
      sub: tech?.ma200_pct != null ? fmtPct(tech.ma200_pct, 1, true) : '长期趋势',
      subCls: tech?.ma200_pct != null ? changeColor(tech.ma200_pct) : 'text-muted',
    },
    { label: 'ATR14%', val: fmtPct(tech?.atr14_pct, 2), sub: '日均波幅', subCls: 'text-muted' },
    {
      label: '52W 回撤',
      val: fmtPct(tech?.dd_52w_pct, 1, true),
      valCls:
        tech?.dd_52w_pct != null && tech.dd_52w_pct <= -15
          ? 'text-neg'
          : tech?.dd_52w_pct != null && tech.dd_52w_pct <= -5
            ? 'text-warn'
            : 'text-primary',
      sub: '距高点',
      subCls: 'text-muted',
    },
  ]

  const triggerCopilot = (prompt: string) => {
    if (onAskCopilot) {
      onAskCopilot(activeSymbol, prompt)
      return
    }
    openCopilot({ focusSymbol: activeSymbol, prompt })
  }

  // Cap header StatusBadge pills to <= 2; demote secondary metadata to ·-separated mono text.
  const secondaryHeaderBadge: { label: string; tone: ObsidianBadgeTone } | null = pendingReview
    ? { label: `待复审 v${pendingReview.version}`, tone: 'info' }
    : earningsDays != null
      ? {
          label: earningsDays === 0 ? '今日财报' : `财报 ${earningsDays}天`,
          tone: earningsDays <= 7 ? 'neg' : earningsDays <= 14 ? 'warn' : 'neutral',
        }
      : bucketMeta
        ? { label: bucketMeta.label, tone: bucketMeta.tone }
        : null

  const headerMetaParts: string[] = []
  if (fact?.name) headerMetaParts.push(fact.name)
  if (bucketMeta && secondaryHeaderBadge?.label !== bucketMeta.label) headerMetaParts.push(bucketMeta.label)
  if (fact?.has_dossier) headerMetaParts.push('已建档')
  if (earningsDays != null && !secondaryHeaderBadge?.label.includes('财报')) {
    headerMetaParts.push(earningsDays === 0 ? '今日财报' : `财报 ${earningsDays}天`)
  }
  if (fact?.as_of) headerMetaParts.push(`截至 ${fact.as_of}`)
  if (isCached) {
    headerMetaParts.push(isLiveLoading ? '缓存预览 · 实时加载中' : q.isError ? '缓存预览 · 实时异常' : '缓存预览')
  }

  return (
    <aside
      aria-label={`标的速览 ${symbol}`}
      className={cn(
        'flex flex-col text-primary',
        docked
          ? 'min-h-0 flex-1 bg-transparent'
          : 'fixed inset-y-0 right-0 z-[45] w-[500px] max-w-[95vw] border-l border-border-strong bg-surface shadow-xl',
      )}
    >
      <header
        className={cn(
          'flex flex-col gap-2.5 px-4 pt-3.5 pb-3',
          docked ? 'border-b border-white/10 bg-transparent' : 'border-b border-border bg-surface',
        )}
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-lg font-semibold tracking-tight text-primary">{activeSymbol}</span>
              {kind && <StatusBadge tone={kind.tone}>{kind.label}</StatusBadge>}
              {secondaryHeaderBadge && (
                <StatusBadge tone={secondaryHeaderBadge.tone}>{secondaryHeaderBadge.label}</StatusBadge>
              )}
              {fact?.sector_etf && (
                <Link
                  to={`/market?tab=breadth_sectors&symbol=${encodeURIComponent(fact.sector_etf)}`}
                  onClick={onClose}
                  className="inline-flex items-center gap-1 font-mono text-xs text-info transition-colors hover:text-primary"
                >
                  <span>板块 {fact.sector_etf}</span>
                  <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                </Link>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 font-mono text-xs text-secondary tabular-nums">
              {headerMetaParts.length > 0
                ? headerMetaParts.join(' · ')
                : isLiveLoading
                  ? `正在加载 ${activeSymbol} 实时速览…`
                  : '全局标的检视器'}
            </div>
          </div>
          {!docked && (
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭标的速览"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>

        <div
          role="tablist"
          aria-label="标的检视器标签"
          className="grid w-full grid-cols-3 gap-1 rounded-full border border-white/12 bg-white/[0.04] p-0.5"
        >
          {(
            [
              {
                id: 'overview',
                label: '速览与提醒',
                ariaLabel: firedTriggerCount > 0 ? `速览与提醒 (${firedTriggerCount})` : '速览与提醒',
                badge: firedTriggerCount > 0 ? String(firedTriggerCount) : null,
              },
              {
                id: 'valuation',
                label: '估值与财报',
                ariaLabel: '5Y 估值河流 & 4Q 财报',
                badge: null,
              },
              {
                id: 'research',
                label: 'AI 研报',
                ariaLabel: pendingReview ? 'AI 买方研报 & 重估 (待审)' : 'AI 买方研报 & 重估',
                badge: pendingReview ? '待审' : null,
              },
            ] as const
          ).map((tab) => {
            const selected = activeTab === tab.id
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={selected}
                aria-label={tab.ariaLabel}
                title={tab.ariaLabel}
                onClick={() => setActiveTab(tab.id)}
                className={cn(
                  'inline-flex min-w-0 items-center justify-center gap-1 rounded-full px-2 py-1.5 text-xs font-medium transition-colors',
                  selected
                    ? 'bg-white/[0.14] text-primary shadow-[inset_0_1px_0_rgba(255,255,255,0.22)]'
                    : 'text-secondary hover:text-primary',
                )}
              >
                <span className="truncate">{tab.label}</span>
                {tab.badge && (
                  <span className="shrink-0 rounded-full border border-white/15 bg-white/[0.08] px-1.5 py-0.5 font-mono text-xs text-info">
                    {tab.badge}
                  </span>
                )}
              </button>
            )
          })}
        </div>
      </header>

        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-8 text-table">
          {isLiveLoading && !fact ? (
            <div
              role="status"
              aria-busy="true"
              data-testid="quick-fact-loading-skeleton"
              className="space-y-3 py-4"
            >
              <div className="h-16 animate-pulse rounded-xl bg-white/[0.06]" />
              <div className="h-24 animate-pulse rounded-xl bg-white/[0.05]" />
              <div className="h-20 animate-pulse rounded-xl bg-white/[0.05]" />
            </div>
          ) : q.isError && !fact ? (
            <div role="alert" className="my-4 space-y-2 rounded-md border border-rose-500/30 bg-rose-500/10 p-4 text-rose-200">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-rose-100">{symbol} 实时速览读取失败</span>
                <button
                  type="button"
                  onClick={() => void q.refetch()}
                  className="inline-flex items-center gap-1 rounded border border-rose-400/40 bg-rose-500/18 px-2.5 py-1 text-xs font-medium text-rose-100 hover:bg-rose-500/28"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>重试</span>
                </button>
              </div>
              <p className="text-xs text-rose-200/90">{liveErr}</p>
            </div>
          ) : !fact || fact.symbol.toUpperCase() !== activeSymbol ? (
            <div className="py-5 leading-relaxed text-secondary">
              <p className="font-medium text-primary">暂无 {symbol} 速览快照</p>
              <p className="mt-1.5 text-xs text-muted">
                当前后端尚未返回 <code className="font-mono text-primary">{symbol}</code> 的速览数据（可能未入库日线或接口待同步）。可直接唤起 AI Copilot 查询或检查数据同步状态。
              </p>
            </div>
          ) : activeTab === 'overview' ? (
            <div role="tabpanel" aria-label="速览与提醒" className="divide-y divide-border">
              <section aria-label="现价与阶段涨跌" className="py-4 tabular-nums">
                <div className="flex flex-wrap items-baseline justify-between gap-3">
                  <div className="flex items-baseline gap-3">
                    <span className="text-hero font-mono font-semibold text-primary tabular-nums">
                      {price(fact.price)}
                    </span>
                    <span className={cn('font-mono text-body font-medium', changeColor(fact.ret_1d_pct))}>
                      1D {fmtPct(fact.ret_1d_pct, 2, true)}
                    </span>
                  </div>
                  <div className="flex items-center gap-4 text-table">
                    {(['1M', '3M'] as const).map((horizon) => {
                      const val = horizon === '1M' ? fact.ret_1m_pct : fact.ret_3m_pct
                      return (
                        <span key={horizon} className="inline-flex items-baseline gap-1.5">
                          <span className="text-xs text-muted">{horizon}</span>
                          <span className={cn('font-mono font-medium', changeColor(val))}>{fmtPct(val, 1, true)}</span>
                        </span>
                      )
                    })}
                  </div>
                </div>
              </section>

              <section aria-label="量价技术位" className="py-4">
                <div className="mb-2.5 flex items-center justify-between gap-2">
                  <h3 className="text-table font-semibold text-primary">量价技术位与波动</h3>
                  <div className="flex items-center gap-2 text-xs">
                    {isCached && isLiveLoading && <span className="text-muted">实时均线加载中…</span>}
                    {tech?.vs_ema20_pct != null && (
                      <span className={cn('font-mono tabular-nums', changeColor(tech.vs_ema20_pct))}>
                        较 20EMA {fmtPct(tech.vs_ema20_pct, 1, true)}
                      </span>
                    )}
                  </div>
                </div>
                <dl className="grid grid-cols-3 gap-x-4 gap-y-3 sm:grid-cols-5 tabular-nums">
                  {techItems.map((item) => (
                    <div key={item.label}>
                      <dt className="text-xs text-secondary">{item.label}</dt>
                      <dd className={cn('mt-0.5 font-mono text-body font-semibold text-primary', item.valCls)}>
                        {item.val}
                      </dd>
                      <dd className={cn('text-xs', item.subCls)}>{item.sub}</dd>
                    </div>
                  ))}
                </dl>
              </section>

              <section aria-label="观察提醒与预设规则" className="space-y-3 py-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
                    <Target className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                    <span>观察触发规则与一键预设</span>
                  </h3>
                  <StatusBadge tone={firedTriggerCount > 0 ? 'warn' : triggers.length > 0 ? 'neutral' : 'stale'}>
                    {firedTriggerCount > 0
                      ? `已触发 ${firedTriggerCount}/${triggers.length}`
                      : triggers.length > 0
                        ? `监控中 ${triggers.length} 条`
                        : '暂无提醒'}
                  </StatusBadge>
                </div>

                {triggers.length > 0 ? (
                  <ul className="space-y-2">
                    {triggers.map((t) => (
                      <li
                        key={t.id}
                        data-trigger-state={t.triggered ? 'fired' : 'armed'}
                        className={cn(
                          'flex flex-col gap-1 rounded-md border px-3 py-2 text-xs tabular-nums',
                          t.triggered
                            ? 'border-amber-400/40 bg-amber-500/12'
                            : 'border-border bg-surface/75',
                        )}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <StatusBadge tone={t.triggered ? 'warn' : 'neutral'}>
                              {t.triggered ? '● 已触发' : '○ 监控中'}
                            </StatusBadge>
                            <span className="font-mono font-semibold text-primary">{formatV8TriggerRule(t)}</span>
                          </div>
                          <span className="font-mono text-secondary">
                            当前 {formatV8TriggerValue(t.metric, t.current_value)}
                          </span>
                        </div>
                        {t.note && <p className="text-xs text-secondary">{t.note}</p>}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-xs text-muted">
                    当前尚未为 {activeSymbol} 配置观察提醒。点击下方一键预设，即刻在 AI Copilot 生成 Ring 1 确认卡片。
                  </p>
                )}

                <div aria-label="一键提醒预设" className="flex flex-wrap items-center gap-1.5 pt-0.5">
                  <span className="inline-flex items-center gap-1 text-xs text-secondary">
                    <Bell className="h-3 w-3 text-secondary" aria-hidden="true" />
                    <span>一键设提醒：</span>
                  </span>
                  {visibleAlertPresets.map((preset) => (
                    <button
                      key={preset.key}
                      type="button"
                      onClick={() => triggerCopilot(preset.buildPrompt(activeSymbol))}
                      className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 py-1 text-xs font-medium text-primary transition-colors hover:bg-hover"
                    >
                      <span>{preset.label}</span>
                    </button>
                  ))}
                </div>
              </section>

              <section aria-label="财务排雷速检" className="py-4">
                <div className="mb-2.5 flex items-center justify-between gap-2">
                  <h3 className="text-table font-semibold text-primary">客观财务排雷</h3>
                  <span className="text-xs text-muted">
                    {isLiveLoaded && checkupChips.length > 0
                      ? `${checkupChips.length} 项自动事实`
                      : isLiveLoading
                        ? '实时加载中…'
                        : q.isError
                          ? '加载失败'
                          : isCached
                            ? '缓存预览（无排雷明细）'
                            : isStockLike
                              ? '暂无 SEC 季报明细'
                              : '非 SEC 财报标的'}
                  </span>
                </div>
                {isLiveLoaded && checkupChips.length > 0 ? (
                  <ul className="divide-y divide-border">
                    {checkupChips.map((chip) => {
                      const meta = CHIP_META[chip.status] ?? CHIP_META.na
                      return (
                        <li
                          key={chip.key}
                          className="flex items-start justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                        >
                          <div className="min-w-0">
                            <div className="font-medium text-primary">{chip.label}</div>
                            <div className="mt-0.5 text-xs leading-normal text-secondary tabular-nums">
                              {chip.summary}
                            </div>
                          </div>
                          <StatusBadge tone={meta.tone}>
                            {chip.status === 'pass' ? (
                              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                            ) : chip.status === 'warn' ? (
                              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                            ) : (
                              <HelpCircle className="h-3 w-3" aria-hidden="true" />
                            )}
                            <span>{meta.label}</span>
                          </StatusBadge>
                        </li>
                      )
                    })}
                  </ul>
                ) : isLiveLoading ? (
                  <div role="status" aria-busy="true" className="space-y-2">
                    <div className="h-9 animate-pulse rounded bg-white/[0.06]" />
                    <p className="text-xs text-muted">正在拉取实时 SEC 财报排雷与同业对比…</p>
                  </div>
                ) : q.isError ? (
                  <div
                    role="alert"
                    className="flex items-center justify-between gap-3 rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-200"
                  >
                    <span className="min-w-0">实时排雷读取失败（{liveErr}），下方仅展示缓存预览。</span>
                    <button
                      type="button"
                      onClick={() => void q.refetch()}
                      className="inline-flex shrink-0 items-center gap-1 rounded border border-rose-400/40 bg-rose-500/18 px-2.5 py-1 text-xs font-medium text-rose-100 hover:bg-rose-500/28"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      <span>重试</span>
                    </button>
                  </div>
                ) : (
                  <p className="text-xs leading-normal text-muted">
                    {isCached
                      ? '实时速览接口未返回该标的排雷明细，下方仅展示已缓存的估值与技术位预览。'
                      : isStockLike
                        ? '暂无 SEC EDGAR 季报排雷明细，上方已提供量价均线与 52W 回撤快照。'
                        : 'ETF / 指数篮子无 SEC 单体财报排雷项，上方展示量价技术面与相对走势。'}
                  </p>
                )}
              </section>

              {valBand && (
                <section aria-label="5Y 历史估值分位带" className="py-4 tabular-nums">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <h3 className="text-table font-semibold text-primary">
                        5Y 历史估值分位带（{formatBandMetric(valBand.metric)}）
                      </h3>
                      {isCached && <StatusBadge tone="warn">缓存预览</StatusBadge>}
                    </div>
                    <div className="flex items-center gap-2 text-xs">
                      <span className="font-mono font-semibold text-primary">
                        当前 {fmtMult(valBand.current, valBand.metric)}
                      </span>
                      {valBand.band_pct != null && (
                        <StatusBadge tone={valBand.band_pct >= 80 ? 'neg' : valBand.band_pct <= 20 ? 'pos' : 'info'}>
                          5Y {fmtPct(valBand.band_pct, 0)}
                        </StatusBadge>
                      )}
                    </div>
                  </div>
                  {bandGeom ? (
                    <div className="mt-3">
                      <div className="grid grid-cols-3 gap-2 font-mono text-xs">
                        <div>
                          <div className="font-sans text-secondary">P20</div>
                          <div className="font-semibold text-pos">{fmtMult(valBand.p20, valBand.metric)}</div>
                        </div>
                        <div className="text-center">
                          <div className="font-sans text-secondary">P50 中位</div>
                          <div className="font-semibold text-primary">{fmtMult(valBand.p50, valBand.metric)}</div>
                        </div>
                        <div className="text-right">
                          <div className="font-sans text-secondary">P80</div>
                          <div className="font-semibold text-neg">{fmtMult(valBand.p80, valBand.metric)}</div>
                        </div>
                      </div>
                      <div className="relative mt-2.5 flex h-5 items-center">
                        <div className="h-1.5 w-full rounded-full bg-surface" />
                        <div
                          className="absolute h-2 rounded-full bg-sky-500/25 ring-1 ring-sky-400/30"
                          style={{
                            left: `${bandGeom.p20Pct}%`,
                            width: `${Math.max(2, bandGeom.p80Pct - bandGeom.p20Pct)}%`,
                          }}
                        />
                        <div
                          className="absolute h-3.5 w-[2px] -translate-x-1/2 bg-sky-400"
                          style={{ left: `${bandGeom.p50Pct}%` }}
                        />
                        {bandGeom.currPct != null && (
                          <div
                            data-testid="quick-fact-current-dot"
                            className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-sky-300 bg-primary ring-2 ring-sky-400/25"
                            style={{ left: `${bandGeom.currPct}%` }}
                          />
                        )}
                      </div>
                    </div>
                  ) : (
                    <p className="mt-2 text-xs text-muted">5Y 分位样本不足，暂无法绘制区间轨。</p>
                  )}
                </section>
              )}

              {rdcf && (rdcf.implied_growth_pct != null || rdcf.rev_cagr_3y_pct != null) && (
                <section aria-label="反向 DCF 隐含增速对照" className="py-4 tabular-nums">
                  <div className="mb-2.5 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <h3 className="text-table font-semibold text-primary">反向 DCF 隐含增速 vs 3Y 营收 CAGR</h3>
                      {isCached && <StatusBadge tone="warn">缓存预览</StatusBadge>}
                    </div>
                    <span className="text-xs text-muted">次级参考</span>
                  </div>
                  <dl className="grid grid-cols-3 gap-4">
                    <div>
                      <dt className="text-xs text-secondary">隐含起步增速</dt>
                      <dd className="mt-0.5 font-mono text-base font-semibold text-primary">
                        {fmtPct(rdcf.implied_growth_pct, 1)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary">3Y 营收 CAGR</dt>
                      <dd className="mt-0.5 font-mono text-base font-semibold text-primary">
                        {fmtPct(rdcf.rev_cagr_3y_pct, 1)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary">预期差</dt>
                      <dd
                        className={cn(
                          'mt-0.5 font-mono text-base font-semibold',
                          rdcfGap == null
                            ? 'text-muted'
                            : rdcfGap <= 0
                              ? 'text-pos'
                              : rdcfGap <= 5
                                ? 'text-warn'
                                : 'text-neg',
                        )}
                      >
                        {rdcfGap != null ? `${rdcfGap > 0 ? '+' : ''}${rdcfGap.toFixed(1)}pp` : '—'}
                      </dd>
                    </div>
                  </dl>
                </section>
              )}

              <section aria-label="GrokBot 近期新闻催化" className="space-y-2.5 py-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
                    <Newspaper className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                    <span>GrokBot 近期新闻催化</span>
                  </h3>
                  <StatusBadge tone={briefs.length > 0 ? 'info' : 'stale'}>{briefs.length} 条</StatusBadge>
                </div>
                {briefs.length === 0 ? (
                  <p className="text-xs text-muted">近 14 日暂无 GrokBot 个股催化简报。</p>
                ) : (
                  <ul className="space-y-2">
                    {briefs.slice(0, 5).map((b) => {
                      const sLabel = b.sentiment > 0 ? '偏多' : b.sentiment < 0 ? '偏空' : '中性'
                      return (
                        <li
                          key={b.id}
                          className="flex flex-col gap-1 rounded-md border border-border bg-surface/75 px-3 py-2 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={cn(
                                  'h-2 w-2 shrink-0 rounded-full',
                                  b.sentiment > 0 ? 'bg-emerald-400' : b.sentiment < 0 ? 'bg-rose-400' : 'bg-slate-400',
                                )}
                                aria-label={sLabel}
                                title={sLabel}
                              />
                              <StatusBadge tone={b.importance >= 3 ? 'warn' : 'neutral'}>
                                {CATALYST_LABELS[b.catalyst_type] ?? b.catalyst_type}
                              </StatusBadge>
                              <span className="text-muted">{b.source_name}</span>
                            </div>
                            <span className="font-mono text-muted tabular-nums">{b.published_at.slice(0, 10)}</span>
                          </div>
                          {isSafeHttpsUrl(b.source_url) ? (
                            <a
                              href={b.source_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="font-medium text-primary hover:text-info hover:underline"
                            >
                              {b.title} ↗
                            </a>
                          ) : (
                            <span className="font-medium text-primary">{b.title}</span>
                          )}
                          {b.summary && <p className="line-clamp-2 text-xs text-secondary">{b.summary}</p>}
                        </li>
                      )
                    })}
                  </ul>
                )}
              </section>

              {autoPeers.length > 0 && (
                <section aria-label="同业速切" className="py-4">
                  <div className="mb-2.5 flex items-center justify-between gap-2">
                    <h3 className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
                      <Layers className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                      <span>自动同业速览</span>
                    </h3>
                    <span className="text-xs text-muted tabular-nums">{autoPeers.length} 只</span>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {autoPeers.map((peer) => (
                      <button
                        key={peer.symbol}
                        type="button"
                        onClick={() => onSelectSymbol?.(peer.symbol)}
                        title={peer.name ? `${peer.symbol} · ${peer.name}` : peer.symbol}
                        className="inline-flex items-center gap-2 rounded-md border border-border-strong bg-surface px-2.5 py-1.5 font-mono text-xs tabular-nums transition-colors hover:bg-hover"
                      >
                        <span className="font-semibold text-primary">{peer.symbol}</span>
                        {peer.ret_1m_pct != null && (
                          <span className={changeColor(peer.ret_1m_pct)}>{fmtPct(peer.ret_1m_pct, 1, true)}</span>
                        )}
                        {peer.pe != null ? (
                          <span className="text-muted">PE {peer.pe.toFixed(1)}x</span>
                        ) : peer.ev_sales != null ? (
                          <span className="text-muted">EV/S {peer.ev_sales.toFixed(2)}x</span>
                        ) : null}
                      </button>
                    ))}
                  </div>
                </section>
              )}
            </div>
          ) : activeTab === 'valuation' ? (
            <div role="tabpanel" aria-label="5Y 估值河流与 4Q 财报" className="space-y-4 py-4">
              {isStockLike ? (
                <MultipleHistoryChart
                  symbol={activeSymbol}
                  defaultMetric={resolveDefaultMultipleMetric(fact)}
                  row={tab2Row}
                />
              ) : (
                <div className="tb-plate p-4 text-xs text-secondary">
                  ETF / 指数篮子不适用单体公司 5Y 财务倍数河流；下方提供同业可比对照表。
                </div>
              )}

              {isStockLike && (
                <section aria-label="近 4 季财报质量" className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-table font-semibold text-primary">近 4 季财务质量与现金流</h3>
                    {tab2Row && (
                      <span className="text-xs text-secondary tabular-nums">
                        毛利趋势 <strong className="text-primary">{tab2Row.quality_4q.gross_margin_trend ?? '—'}</strong> ·
                        TTM CFO/净利{' '}
                        <strong className="font-mono text-primary">
                          {fmtMultFixed(tab2Row.quality_4q.ttm_cfo_to_net_income, 2)}
                        </strong>
                      </span>
                    )}
                  </div>
                  {tab2ValuationQuery.isPending ? (
                    <div role="status" aria-busy="true" className="h-44 animate-pulse rounded-lg bg-surface" />
                  ) : tab2Row && tab2Row.quality_4q.quarters.length > 0 ? (
                    <>
                      <QuarterlyQualityBars quarters={tab2Row.quality_4q.quarters} />
                      <div className="overflow-hidden rounded-lg border border-border bg-surface">
                        <DataTable
                          ariaLabel="近 4 季财务质检表"
                          columns={QUARTER_COLS}
                          rows={tab2Row.quality_4q.quarters}
                          getRowKey={(rowQ) => rowQ.date}
                          stickyHeader={false}
                        />
                      </div>
                    </>
                  ) : (
                    <p className="rounded-lg border border-border bg-surface px-4 py-3 text-xs text-muted">
                      暂无近 4 季 SEC EDGAR 财报明细（可通过 <code className="font-mono text-primary">tb data sync-fundamentals</code> 同步）。
                    </p>
                  )}
                </section>
              )}

              <section aria-label="自动同业对比表" className="space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
                    <Layers className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                    <span>自动同业对比</span>
                  </h3>
                  <span className="text-xs text-muted tabular-nums">点击行切换检视 · {autoPeers.length} 只</span>
                </div>
                <div className="overflow-hidden rounded-lg border border-border bg-surface">
                  <DataTable
                    ariaLabel="自动同业对比表"
                    columns={peerColumns}
                    rows={autoPeers}
                    getRowKey={(p) => p.symbol}
                    onRowClick={(p) => onSelectSymbol?.(p.symbol)}
                    stickyHeader={false}
                    emptyMessage="暂无自动同业可比标的"
                  />
                </div>
              </section>
            </div>
          ) : (
            <div role="tabpanel" aria-label="AI 买方研报与重估" className="space-y-4 py-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border-strong bg-elevated px-4 py-3">
                <div className="min-w-0 space-y-0.5">
                  <div className="text-table font-semibold text-primary">自主买方研究与增量重估</div>
                  <p className="text-xs text-secondary">
                    基于 SEC 财报事实、行业手册与 5Y 估值锚生成 Bear/Base/Bull 草案，经 Critic 质检后进入人工复审队列。
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    triggerCopilot(
                      `/research ${activeSymbol} 请执行买方深度研究或增量重估，输出 Bear/Base/Bull 目标价区间、核心假设变动与证伪清单。`,
                    )
                  }
                  className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-primary transition-colors hover:bg-hover"
                >
                  <span>让 AI 深度研究 / 增量重估</span>
                </button>
              </div>

              {pendingReview && (
                <PendingReviewSection
                  symbol={activeSymbol}
                  review={pendingReview}
                  fallbackPrice={fact.price}
                  fallbackOldBase={activeDossier?.base_target}
                  onOpenCopilot={triggerCopilot}
                />
              )}

              {activeDossier ? (
                <ActiveDossierSection dossier={activeDossier} currentPrice={fact.price} />
              ) : (
                <section aria-label="当前基准买方研报" className="tb-plate p-4 text-xs text-secondary">
                  <div className="font-medium text-primary">暂无已生效基准买方研报</div>
                  <p className="mt-1 text-muted">
                    {activeSymbol} 尚未建立 active 状态的 <code className="font-mono text-primary">dossier/1</code> 档案；点击上方按钮即可触发 AI 买方深度研究。
                  </p>
                </section>
              )}

              {sectorPlaybook ? (
                <SectorPlaybookSection playbook={sectorPlaybook} onSelectSymbol={onSelectSymbol} />
              ) : (
                <section aria-label="所属行业研究手册" className="tb-plate p-4 text-xs text-secondary">
                  <div className="font-medium text-primary">尚未关联行业研究手册</div>
                  <p className="mt-1 text-muted">
                    可在 AI Copilot 中使用 <code className="font-mono text-info">/research</code> 生成所属行业的三证框架与核心估值锚 Playbook。
                  </p>
                </section>
              )}
            </div>
          )}
        </div>

        <footer
          className={cn(
            'flex flex-wrap items-center justify-between gap-3 px-4 py-3',
            docked ? 'border-t border-white/10 bg-transparent' : 'border-t border-border bg-surface',
          )}
        >
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() =>
                triggerCopilot(
                  isStockLike
                    ? `请结合当前实时事实、5Y 估值分位与近期新闻催化，全面解读 ${activeSymbol} 的关键观察位与风险点。`
                    : `请结合当前量价均线、52W 回撤与跨资产资金流，全面解读 ${activeSymbol} 的关键观察位与风险点。`,
                )
              }
              title={`在 AI Copilot 分析 ${activeSymbol}`}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-elevated px-3 text-xs font-medium text-primary transition-colors hover:bg-hover"
            >
              <span>问 Copilot 此标的</span>
            </button>
            {!isStockLike && (
              <Link
                to="/market?tab=cross_asset"
                onClick={onClose}
                className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-canvas px-3 text-xs font-medium text-info transition-colors hover:bg-hover"
              >
                <span>在跨资产记分牌查看</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            )}
          </div>
          {!docked && (
            <button
              type="button"
              onClick={onClose}
              className="inline-flex h-8 items-center rounded-md border border-border-strong bg-canvas px-3 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              关闭 (Esc)
            </button>
          )}
        </footer>
      </aside>
  )
}
