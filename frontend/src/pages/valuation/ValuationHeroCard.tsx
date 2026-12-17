import { AlertTriangle, ArrowUpRight, CheckCircle2, HelpCircle, ShieldCheck, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import type { DossierSummaryItem, DossierViewResponse, ValuationFactsRow, ValuationMacroContextModel } from '@/api/queries'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  evaluateForensicChecks,
  fmtBillions,
  fmtPct,
  fmtSignedPct,
  freshnessLabel,
  MODEL_BADGE,
  primaryMultiple,
  zoneBadgeTone,
} from './helpers'

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const RISK_TONE: Record<ValuationMacroContextModel['risk_level'], StatusBadgeTone> = { normal: 'pos', alert: 'warn', high: 'neg', unknown: 'neutral' }
const QUAD_TONE: Record<string, StatusBadgeTone> = { 领先: 'pos', 改善: 'info', 转弱: 'warn', 落后: 'neg' }

function formatSectorIndustry(sector: string | null | undefined, industry: string | null | undefined): string {
  const s = sector?.trim() || ''
  const i = industry?.trim() || ''
  if (!s && !i) return '未分类'
  if (!i || i === '—' || s.toLowerCase() === i.toLowerCase()) return s || i
  if (!s) return i
  return `${s} · ${i}`
}

/** Compact Bear-Base-Bull visual gauge for Inbox & Archive tables (hard 12px floor). */
export function TargetRangeMiniGauge({ summary }: { summary: DossierSummaryItem | undefined }) {
  if (!summary) return <span className="text-xs text-muted">—</span>
  const { bear_target: bear, base_target: base, bull_target: bull, range_position_pct: pos } = summary
  if (bear == null || bull == null || bull <= bear || pos == null) return <span className="text-xs text-muted">数据缺</span>
  const basePct = base != null ? clamp(((base - bear) / (bull - bear)) * 100, 8, 92) : 50
  const dotCls = pos < 0 ? 'bg-emerald-400' : pos > 100 ? 'bg-rose-400' : (summary.base_upside_pct ?? 0) >= 0 ? 'bg-emerald-400' : 'bg-amber-400'

  return (
    <div
      className="inline-flex items-center gap-1.5"
      title={`Bear ${price(bear)} · 现价 ${price(summary.price)} · Base ${price(base)} · Bull ${price(bull)}（${pos.toFixed(0)}%）`}
    >
      {pos < 0 && <span className="text-xs font-semibold text-pos" aria-label="低于 Bear">◀</span>}
      <div className="relative flex h-4 w-24 items-center">
        <div className="h-[3px] w-full rounded bg-hover" />
        <div className="absolute left-0 h-2.5 w-[2px] bg-slate-500" />
        <div className="absolute right-0 h-2.5 w-[2px] bg-slate-500" />
        <div className="absolute h-3 w-[2px] -translate-x-1/2 bg-info" style={{ left: `${basePct}%` }} />
        <div
          className={cn('absolute h-2.5 w-2.5 -translate-x-1/2 rounded-full border border-canvas shadow-[0_0_8px_rgba(56,189,248,0.45)]', dotCls)}
          style={{ left: `${clamp(pos, 0, 100)}%` }}
        />
      </div>
      {pos > 100 && <span className="text-xs font-semibold text-neg" aria-label="高于 Bull">▶</span>}
    </div>
  )
}

function PriceTrackBar({
  loPct,
  hiPct,
  midPct,
  pricePct,
  bandCls,
  midCls,
  midTitle,
  priceTitle,
}: {
  loPct: number
  hiPct: number
  midPct: number | null
  pricePct: number | null
  bandCls: string
  midCls: string
  midTitle: string
  priceTitle: string
}) {
  return (
    <div className="relative my-1 flex h-6 items-center">
      <div className="h-2 w-full rounded-full bg-elevated" />
      <div className={cn('absolute h-2.5 rounded-full ring-1', bandCls)} style={{ left: `${loPct}%`, width: `${Math.max(3, hiPct - loPct)}%` }} />
      {midPct != null && <div className={cn('absolute h-4 w-[2px] -translate-x-1/2', midCls)} style={{ left: `${midPct}%` }} title={midTitle} />}
      {pricePct != null && (
        <div
          data-current-price-marker="true"
          className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-canvas bg-primary ring-2 ring-sky-400/35 shadow-[0_0_12px_rgba(56,189,248,0.65)]"
          style={{ left: `${pricePct}%` }}
          title={priceTitle}
        />
      )}
    </div>
  )
}

/** Unified Single-Stock Valuation Hero: Identity + Dual Parallel Price Ruler + 3 Forensic Health Pills. */
export function ValuationHeroCard({
  row,
  macroContext,
  dossierView,
  onOpenQuickFact,
}: {
  row: ValuationFactsRow
  macroContext: ValuationMacroContextModel
  dossierView: DossierViewResponse | null
  onOpenQuickFact: () => void
}) {
  const [activeCheckKey, setActiveCheckKey] = useState<string | null>(null)
  const checks = evaluateForensicChecks(row)
  const prim = primaryMultiple(row)
  const pb = row.price_bands
  const primaryBand = pb.bands.find((b) => b.is_primary) ?? null
  const sc = row.sector_context
  const bear = dossierView?.live.targets.bear
  const base = dossierView?.live.targets.base
  const bull = dossierView?.live.targets.bull
  const groundingHash = dossierView?.dossier.tb_data_hash?.trim() || null
  const sectorMeta = formatSectorIndustry(row.sector, row.industry)

  const has5y = row.price != null && pb.primary_p20_price != null && pb.primary_median_price != null && pb.primary_p80_price != null && pb.primary_p80_price > pb.primary_p20_price
  const hasThesis = dossierView != null && bear?.target_price != null && bull?.target_price != null && bull.target_price > bear.target_price

  const axis = (() => {
    const pts = [
      ...(row.price != null ? [row.price] : []),
      ...(has5y ? [pb.primary_p20_price!, pb.primary_p80_price!] : []),
      ...(hasThesis ? [bear!.target_price!, bull!.target_price!, ...(base?.target_price != null ? [base.target_price] : [])] : []),
    ]
    if (pts.length < 2) return null
    const lo = Math.min(...pts) * 0.93
    const hi = Math.max(...pts) * 1.07
    const span = Math.max(1e-6, hi - lo)
    const pct = (val: number) => clamp(((val - lo) / span) * 100, 2, 98)
    return { pct, pricePct: row.price != null ? pct(row.price) : null }
  })()

  const fresh = dossierView ? freshnessLabel(dossierView.live.freshness.state) : null
  const freshReasons = dossierView
    ? [
        dossierView.live.freshness.earnings_since_research && '财报后未复核',
        dossierView.live.freshness.filing_since_research && '新 10-Q/10-K 申报',
        dossierView.live.freshness.review_overdue && '超复核期',
        dossierView.live.freshness.price_drifted && dossierView.live.freshness.price_drift_pct != null && `漂移 ${fmtSignedPct(dossierView.live.freshness.price_drift_pct, 1)}`,
      ].filter((x): x is string => Boolean(x))
    : []
  const expandedCheck = checks.find((c) => c.key === activeCheckKey) ?? null

  return (
    <section aria-label="估值总览与双轨价格标尺" className="tb-glass flex flex-col gap-3.5 rounded-xl p-4">
      <div className="flex flex-col gap-2.5 border-b border-border pb-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="font-mono text-heading font-semibold text-primary">{row.symbol}</h2>
              <span className="text-body font-medium text-secondary">{row.name ?? '—'}</span>
              <span className={cn('rounded border px-2 py-0.5 text-xs font-medium', MODEL_BADGE[row.active_model])}>{row.model_label}</span>
              {row.facts_source && <StatusBadge tone="neutral">{row.facts_source}</StatusBadge>}
              {groundingHash && (
                <StatusBadge
                  tone="pos"
                  title={`研究档案已通过 dossier/1 事实指纹锚定（tb_data_hash: ${groundingHash}），支持 CLI tb valuation dossier verify-grounding 校验`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                  <span data-grounding-seal="verified">事实已锚定 · #{groundingHash.slice(0, 8)}</span>
                </StatusBadge>
              )}
            </div>
            <p className="text-xs text-muted tabular-nums">
              {sectorMeta} · 市值 {fmtBillions(row.market_cap)} · EV {fmtBillions(row.enterprise_value)} · 财报截至 {row.data_date ?? '—'}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-4 tabular-nums">
            <div className="text-right">
              <div className="font-mono text-kpi font-semibold tracking-tight text-primary">{price(row.price)}</div>
              <div className="text-xs text-muted">
                截至 {row.as_of ?? '—'} · {prim.label} <strong className="font-mono text-secondary">{prim.value}</strong>
                {prim.stats?.percentile_5y != null && ` (5Y ${prim.stats.percentile_5y.toFixed(0)}%)`}
              </div>
            </div>
            <button
              type="button"
              onClick={onOpenQuickFact}
              className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-elevated px-3 text-xs font-medium text-info hover:bg-hover"
            >
              <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
              <span>技术面速览</span>
            </button>
          </div>
        </div>

        <section aria-label="客观宏观与板块背景" className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          <Link to="/market?tab=macro" className="inline-flex items-center gap-1.5 rounded-md border border-border bg-canvas px-2.5 py-1 text-secondary hover:border-border-strong hover:text-primary">
            <span>REAL10Y</span>
            <strong className="font-mono text-primary">{fmtPct(macroContext.real10y_level_pct, 2)}</strong>
            {macroContext.real10y_percentile_5y != null && <span className="text-muted">5Y {macroContext.real10y_percentile_5y.toFixed(0)}%</span>}
            <ArrowUpRight className="h-3.5 w-3.5 text-info" aria-hidden="true" />
          </Link>
          {sc.sector_etf ? (
            <Link to={`/market?tab=breadth_sectors&symbol=${encodeURIComponent(sc.sector_etf)}`} className="inline-flex items-center gap-1.5 rounded-md border border-border bg-canvas px-2.5 py-1 text-secondary hover:border-border-strong hover:text-primary">
              <span>板块</span>
              <strong className="font-mono text-primary">{sc.sector_etf}</strong>
              {sc.sector_etf_label && <span className="text-muted">({sc.sector_etf_label})</span>}
              {sc.rrg_quadrant && <StatusBadge tone={QUAD_TONE[sc.rrg_quadrant] ?? 'neutral'}>RRG {sc.rrg_quadrant}</StatusBadge>}
              {sc.rel_1m_pct != null && <span className={cn('font-mono font-medium', changeColor(sc.rel_1m_pct))}>1M {fmtSignedPct(sc.rel_1m_pct, 1)}</span>}
              <ArrowUpRight className="h-3.5 w-3.5 text-info" aria-hidden="true" />
            </Link>
          ) : (
            <span className="inline-flex items-center rounded-md border border-border bg-canvas px-2.5 py-1 text-muted">板块 ETF 未映射</span>
          )}
          <Link to="/market" className="inline-flex items-center gap-1.5 rounded-md border border-border bg-canvas px-2.5 py-1 text-secondary hover:border-border-strong hover:text-primary">
            <span>市场风险</span>
            <StatusBadge tone={RISK_TONE[macroContext.risk_level]}>{macroContext.risk_conclusion_label}</StatusBadge>
            {macroContext.risk_duration_days != null && <span className="text-muted">{macroContext.risk_duration_days}日</span>}
            <ArrowUpRight className="h-3.5 w-3.5 text-info" aria-hidden="true" />
          </Link>
        </section>
      </div>

      {/* Dual Parallel Price Ruler (Shared Price X-Axis) */}
      <section aria-label="5 年自身历史估值价格带" className={cn('grid gap-3', dossierView ? 'lg:grid-cols-2' : 'grid-cols-1')}>
        <div className="flex flex-col justify-between gap-2 rounded-md border border-border bg-canvas p-3.5 tabular-nums">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-table font-semibold text-primary">5Y 自身历史估值分位带</h3>
              {pb.primary_label && (
                <span className="text-xs text-muted">主口径 {pb.primary_label}{pb.primary_independent_quarters != null ? ` · ${pb.primary_independent_quarters} 季` : ''}</span>
              )}
            </div>
            {pb.primary_position_zone && pb.primary_position_label && (
              <StatusBadge tone={zoneBadgeTone(pb.primary_position_zone)}>
                {pb.primary_position_label}{pb.primary_percentile_5y != null ? ` (${pb.primary_percentile_5y.toFixed(0)}%)` : ''}
              </StatusBadge>
            )}
          </div>
          {has5y && axis ? (
            <>
              <div className="grid grid-cols-3 gap-2">
                <div><div className="text-xs text-muted">5Y P20 参考价</div><div className="font-mono text-body font-semibold text-pos">{price(pb.primary_p20_price)}</div></div>
                <div className="text-center"><div className="text-xs text-muted">5Y P50 中位</div><div className="font-mono text-body font-semibold text-primary">{price(pb.primary_median_price)}</div></div>
                <div className="text-right"><div className="text-xs text-muted">5Y P80 参考价</div><div className="font-mono text-body font-semibold text-neg">{price(pb.primary_p80_price)}</div></div>
              </div>
              <PriceTrackBar
                loPct={axis.pct(pb.primary_p20_price!)}
                hiPct={axis.pct(pb.primary_p80_price!)}
                midPct={axis.pct(pb.primary_median_price!)}
                pricePct={axis.pricePct}
                bandCls="bg-sky-500/28 ring-sky-400/35"
                midCls="bg-sky-400"
                midTitle={`5Y P50 ${price(pb.primary_median_price)}`}
                priceTitle={`现价 ${price(row.price)}`}
              />
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary">
                <span>区间位置 <strong className="font-mono text-primary">{primaryBand?.band_position_pct != null ? `${primaryBand.band_position_pct.toFixed(1)}%` : '—'}</strong></span>
                {row.reverse_dcf_range.eligible && row.reverse_dcf_range.base_implied_growth_pct != null && (
                  <span>反向 DCF 隐含增速 <strong className="font-mono text-primary">{fmtPct(row.reverse_dcf_range.base_implied_growth_pct, 1)}</strong></span>
                )}
              </div>
            </>
          ) : (
            <p className="py-3 text-xs text-muted">自身 5 年有效估值价格带样本不足（不补零或外推）。</p>
          )}
        </div>

        {dossierView && fresh && (
          <section aria-label="目标价轨道" className="flex flex-col justify-between gap-2 rounded-md border border-border bg-canvas p-3.5 tabular-nums">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-table font-semibold text-primary">Agent 情景目标价轨道</h3>
                <StatusBadge tone="neutral">v{dossierView.dossier.version}</StatusBadge>
                {dossierView.dossier.status === 'archived' && <StatusBadge tone="stale">已归档</StatusBadge>}
              </div>
              <StatusBadge tone={fresh.tone}>{fresh.text}{freshReasons.length > 0 ? ` · ${freshReasons[0]}` : ''}</StatusBadge>
            </div>
            <div className="grid grid-cols-3 gap-2">
              {(['bear', 'base', 'bull'] as const).map((k, idx) => {
                const t = dossierView.live.targets[k]
                return (
                  <div key={k} className={idx === 1 ? 'text-center' : idx === 2 ? 'text-right' : ''}>
                    <div className="text-xs text-muted">{k[0]!.toUpperCase() + k.slice(1)} ({Math.round(dossierView.dossier.valuation.scenarios[k].probability * 100)}%)</div>
                    <div className="font-mono text-body font-semibold text-primary">{price(t.target_price)}</div>
                    <div className={cn('font-mono text-xs font-medium', changeColor(t.upside_pct))}>{fmtSignedPct(t.upside_pct, 1)}</div>
                  </div>
                )
              })}
            </div>
            {hasThesis && axis ? (
              <PriceTrackBar
                loPct={axis.pct(bear!.target_price!)}
                hiPct={axis.pct(bull!.target_price!)}
                midPct={base?.target_price != null ? axis.pct(base.target_price) : null}
                pricePct={axis.pricePct}
                bandCls="bg-emerald-500/24 ring-emerald-400/35"
                midCls="bg-emerald-400"
                midTitle={`Base 目标 ${price(base?.target_price)}`}
                priceTitle={`现价 ${price(row.price)}`}
              />
            ) : (
              <p className="text-xs text-muted">实时现价或股本缺失，暂无法绘制 Bear→Bull 轨道。</p>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-secondary">
              <span>
                概率加权 <strong className="font-mono text-primary">{price(dossierView.live.prob_weighted.target_price)}</strong>{' '}
                <span className={cn('font-mono', changeColor(dossierView.live.prob_weighted.upside_pct))}>({fmtSignedPct(dossierView.live.prob_weighted.upside_pct, 1)})</span>
              </span>
              <span className="text-muted">研究日 {dossierView.dossier.research_as_of} · 复核 {dossierView.dossier.review_by}</span>
            </div>
          </section>
        )}
      </section>

      {/* 3 Interactive Forensic Health Pills */}
      <section aria-label="零人工客观体检" className="flex flex-col gap-2">
        <div role="list" aria-label="三项客观排雷核查" className="grid grid-cols-1 gap-2 md:grid-cols-3">
          {checks.map((item) => {
            const isExpanded = activeCheckKey === item.key
            const tone: StatusBadgeTone = item.status === 'pass' ? 'pos' : item.status === 'warn' ? 'warn' : 'stale'
            return (
              <button
                key={item.key}
                type="button"
                role="listitem"
                data-check-key={item.key}
                data-check-status={item.status}
                aria-expanded={isExpanded}
                onClick={() => setActiveCheckKey((prev) => (prev === item.key ? null : item.key))}
                className={cn(
                  'flex flex-col gap-1 rounded-md border px-3 py-2 text-left transition-colors',
                  item.status === 'warn' ? 'border-amber-500/30 bg-amber-500/8 hover:bg-amber-500/14' : item.status === 'na' ? 'border-dashed border-border bg-canvas/70 hover:bg-hover/40' : 'border-border bg-canvas hover:bg-hover/40',
                  isExpanded && 'ring-1 ring-info/50',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-medium text-secondary">{item.title}</span>
                  <StatusBadge tone={tone}>
                    {item.status === 'pass' ? <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> : item.status === 'warn' ? <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" /> : <HelpCircle className="h-3.5 w-3.5" aria-hidden="true" />}
                    <span>{item.statusLabel}</span>
                  </StatusBadge>
                </div>
                <span className="text-table font-semibold text-primary tabular-nums">{item.summary}</span>
              </button>
            )
          })}
        </div>
        {expandedCheck && (
          <div className="rounded-md border border-border bg-elevated px-3 py-2 text-xs text-secondary tabular-nums">
            <strong className="text-primary">{expandedCheck.title}：</strong>{expandedCheck.detail}
          </div>
        )}
      </section>
    </section>
  )
}
