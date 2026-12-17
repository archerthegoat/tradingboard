import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Check, Copy, ExternalLink, Newspaper, ShieldCheck, Sparkles, Target } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { type QuarterQuality, quickFactQuery } from '@/api/queries'
import { DataTable, type DataTableColumn, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  bucketBadgeMeta, CATALYST_LABELS, collectAnomalyFlags, earningsBadgeInfo, fmtBillions, fmtMult, fmtPct,
  fmtSignedPct, formatKeyLevelsCopyText, formatSectorIndustry, formatTriggerMetricValue, formatTriggerRule,
  isDownsideEntryTrigger, isSafeHttpsUrl, medianOf, normalizeFundamentalsHint, resolveBucket,
  resolvePrimaryMultiple, type ValuationRowV7, zoneBadgeTone,
} from './helpers'
import { MultipleHistoryChart } from './MultipleHistoryChart'
import { QuarterlyQualityBars } from './QuarterlyQualityBars'

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const REVISION_TONE: Record<string, StatusBadgeTone> = { 上修: 'pos', 下修: 'neg', 持平: 'neutral' }

const QUARTER_COLS: readonly DataTableColumn<QuarterQuality>[] = [
  { id: 'date', header: '季度', render: (q) => <span className="font-mono text-secondary">{q.date} {q.period ?? ''}</span> },
  { id: 'rev', header: '营收 (YoY)', numeric: true, render: (q) => <span className="whitespace-nowrap text-primary">{fmtBillions(q.revenue)} {q.revenue_yoy_pct != null && <span className="text-muted">({percent(q.revenue_yoy_pct)})</span>}</span> },
  { id: 'gm', header: '毛利率', numeric: true, render: (q) => fmtPct(q.gross_margin_pct, 1) },
  { id: 'cfo', header: '经营现金流', numeric: true, render: (q) => fmtBillions(q.operating_cash_flow) },
  { id: 'ni', header: '净利润', numeric: true, render: (q) => fmtBillions(q.net_income) },
  { id: 'ratio', header: 'CFO/净利', numeric: true, render: (q) => fmtMult(q.cfo_to_net_income, 2) },
  { id: 'ar', header: '应收 (YoY)', numeric: true, render: (q) => <span className="whitespace-nowrap text-primary">{fmtBillions(q.accounts_receivable)} {q.ar_yoy_pct != null && <span className="text-muted">({percent(q.ar_yoy_pct)})</span>}</span> },
]

export function ValuationDecisionSheet({
  row, groundingHash, onOpenQuickFact, onInspectPeer,
}: {
  row: ValuationRowV7; groundingHash: string | null; onOpenQuickFact: () => void; onInspectPeer: (symbol: string) => void
}) {
  const [copied, setCopied] = useState(false)
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const qfQuery = useQuery(quickFactQuery(row.symbol))
  useEffect(() => () => { if (copyTimerRef.current != null) clearTimeout(copyTimerRef.current) }, [])

  const bucket = bucketBadgeMeta(resolveBucket(row))
  const prim = resolvePrimaryMultiple(row)
  const pb = row.price_bands
  const primaryBand = pb.bands.find((b) => b.is_primary) ?? null
  const anomalyFlags = collectAnomalyFlags(row)
  const triggers = row.active_triggers ?? []
  const firedCount = triggers.filter((t) => t.triggered).length
  const briefs = (row.recent_briefs ?? []).slice(0, 3)
  const resolvedRet1m = row.ret_1m_pct ?? qfQuery.data?.ret_1m_pct ?? null
  const earn = earningsBadgeInfo(row)

  const ruler = useMemo(() => {
    if (row.price == null || pb.primary_p20_price == null || pb.primary_median_price == null || pb.primary_p80_price == null || pb.primary_p80_price <= pb.primary_p20_price) return null
    const pts = [row.price, pb.primary_p20_price, pb.primary_p80_price]
    const lo = Math.min(...pts) * 0.93
    const span = Math.max(1e-6, Math.max(...pts) * 1.07 - lo)
    const pct = (v: number) => clamp(((v - lo) / span) * 100, 2, 98)
    return { p20Pct: pct(pb.primary_p20_price), p50Pct: pct(pb.primary_median_price), p80Pct: pct(pb.primary_p80_price), pricePct: pct(row.price) }
  }, [pb.primary_median_price, pb.primary_p20_price, pb.primary_p80_price, row.price])

  const autoPeers = useMemo(() => qfQuery.data?.auto_peers ?? [], [qfQuery.data?.auto_peers])
  const peerComps = useMemo(() => {
    const peMed = medianOf(autoPeers.map((p) => p.pe).filter((v): v is number => v != null))
    const evsMed = medianOf(autoPeers.map((p) => p.ev_sales).filter((v): v is number => v != null))
    const subjPe = row.forward_pe_fy1 ?? row.ttm_pe
    const subjEvs = row.ev_ntm_sales ?? row.ev_sales_ttm
    return [
      peMed != null ? { label: 'PE', subj: fmtMult(subjPe, 1), med: fmtMult(peMed, 1), diff: subjPe != null && peMed > 0 ? ((subjPe - peMed) / peMed) * 100 : null } : null,
      evsMed != null ? { label: 'EV/S', subj: fmtMult(subjEvs, 2), med: fmtMult(evsMed, 2), diff: subjEvs != null && evsMed > 0 ? ((subjEvs - evsMed) / evsMed) * 100 : null } : null,
    ].filter((x): x is NonNullable<typeof x> => x != null)
  }, [autoPeers, row.ev_ntm_sales, row.ev_sales_ttm, row.forward_pe_fy1, row.ttm_pe])

  const handleCopyLevels = async () => {
    try { await navigator.clipboard?.writeText(formatKeyLevelsCopyText(row)) } catch { /* ignore */ }
    setCopied(true)
    if (copyTimerRef.current != null) clearTimeout(copyTimerRef.current)
    copyTimerRef.current = setTimeout(() => setCopied(false), 2000)
  }

  return (
    <article aria-label="单票三问估值决策单" className="flex flex-col gap-3 tabular-nums">
      <header className="tb-glass flex flex-wrap items-start justify-between gap-3 rounded-xl p-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="font-mono text-heading font-semibold text-primary">{row.symbol}</h2>
            <span className="text-body font-medium text-secondary">{row.name ?? '—'}</span>
            <StatusBadge tone={bucket.tone}>{bucket.label}</StatusBadge>
            <StatusBadge tone="neutral" title={prim.ruleLabel}>{prim.label} {prim.formatted}</StatusBadge>
            {groundingHash && (
              <StatusBadge tone="pos" title={`dossier/1 事实指纹锚定 (tb_data_hash: ${groundingHash})`}>
                <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" /><span data-grounding-seal="verified">事实已锚定 · #{groundingHash.slice(0, 8)}</span>
              </StatusBadge>
            )}
          </div>
          <p className="text-xs text-muted">
            {formatSectorIndustry(row.sector, row.industry)} · 市值 {fmtBillions(row.market_cap)} · EV {fmtBillions(row.enterprise_value)} · 财报截至 {row.data_date ?? '—'}{row.facts_source ? ` · ${row.facts_source}` : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="text-right">
            <div className="flex items-baseline justify-end gap-2">
              <span className="font-mono text-kpi font-semibold tracking-tight text-primary">{price(row.price)}</span>
              <span className={cn('font-mono text-table font-medium', changeColor(resolvedRet1m))}>1M {fmtSignedPct(resolvedRet1m, 1)}</span>
            </div>
            <div className="text-xs text-muted">截至 {row.as_of ?? '—'}</div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <a href={`https://www.tradingview.com/chart/?symbol=${encodeURIComponent(row.symbol)}`} target="_blank" rel="noopener noreferrer" className="inline-flex h-8 items-center gap-1.5 rounded-md border border-sky-500/35 bg-sky-500/12 px-2.5 text-xs font-medium text-info hover:bg-sky-500/20">
              <span>在 TradingView 打开 ↗</span><ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
            <button type="button" onClick={() => void handleCopyLevels()} className="inline-flex h-8 items-center gap-1.5 rounded-md border border-border-strong bg-canvas px-2.5 text-xs font-medium text-primary hover:bg-hover">
              {copied ? <Check className="h-3.5 w-3.5 text-pos" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5 text-secondary" aria-hidden="true" />}
              <span>{copied ? '已复制关键位' : '复制关键位'}</span>
            </button>
            <button type="button" onClick={onOpenQuickFact} className="inline-flex h-8 items-center gap-1 rounded-md border border-border bg-elevated px-2.5 text-xs text-secondary hover:bg-hover hover:text-primary">
              <Sparkles className="h-3.5 w-3.5 text-info" aria-hidden="true" /><span>速览</span>
            </button>
          </div>
        </div>
      </header>

      <section aria-label="一、便宜还是贵？" className="tb-glass flex flex-col gap-3 rounded-xl p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-baseline gap-2">
            <h3 className="text-heading font-semibold text-primary">一、便宜还是贵？</h3>
            <span className="text-xs text-secondary">
              主口径 {prim.label} <strong className="font-mono text-primary">{prim.formatted}</strong>
              {prim.stats?.percentile_5y != null && <> · 5Y 分位 <strong className="font-mono text-primary">{prim.stats.percentile_5y.toFixed(0)}%</strong></>}
              <span className="text-muted"> ({prim.ruleLabel})</span>
            </span>
          </div>
          {pb.primary_position_zone && pb.primary_position_label && (
            <StatusBadge tone={zoneBadgeTone(pb.primary_position_zone)}>{pb.primary_position_label}{pb.primary_percentile_5y != null ? ` (${pb.primary_percentile_5y.toFixed(0)}%)` : ''}</StatusBadge>
          )}
        </div>

        <div aria-label="5 年自身历史估值价格带" className="rounded-lg border border-border bg-canvas p-3.5">
          {ruler ? (
            <>
              <div className="grid grid-cols-3 gap-2">
                <div><div className="text-xs text-muted">5Y P20 参考价</div><div className="font-mono text-body font-semibold text-pos">{price(pb.primary_p20_price)}</div></div>
                <div className="text-center"><div className="text-xs text-muted">5Y P50 中位</div><div className="font-mono text-body font-semibold text-primary">{price(pb.primary_median_price)}</div></div>
                <div className="text-right"><div className="text-xs text-muted">5Y P80 参考价</div><div className="font-mono text-body font-semibold text-neg">{price(pb.primary_p80_price)}</div></div>
              </div>
              <div className="relative my-2 flex h-6 items-center">
                <div className="h-2 w-full rounded-full bg-elevated" />
                <div className="absolute h-2.5 rounded-full bg-sky-500/28 ring-1 ring-sky-400/35" style={{ left: `${ruler.p20Pct}%`, width: `${Math.max(3, ruler.p80Pct - ruler.p20Pct)}%` }} />
                <div className="absolute h-4 w-[2px] -translate-x-1/2 bg-sky-400" style={{ left: `${ruler.p50Pct}%` }} title={`5Y P50 ${price(pb.primary_median_price)}`} />
                <div data-current-price-marker="true" className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-canvas bg-primary ring-2 ring-sky-400/35 shadow-[0_0_12px_rgba(56,189,248,0.65)]" style={{ left: `${ruler.pricePct}%` }} title={`现价 ${price(row.price)}`} />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
                <span>区间位置 <strong className="font-mono text-primary">{primaryBand?.band_position_pct != null ? `${primaryBand.band_position_pct.toFixed(1)}%` : '—'}</strong></span>
                <span>{pb.primary_label ?? prim.label}{pb.primary_independent_quarters != null ? ` · ${pb.primary_independent_quarters} 个独立财季` : ''}</span>
              </div>
            </>
          ) : (
            <p className="py-2 text-xs text-muted">自身 5 年有效估值价格带样本不足（严格不补零或外推）。</p>
          )}
        </div>

        <MultipleHistoryChart symbol={row.symbol} defaultMetric={prim.metric} row={row} />

        <div aria-label="自动同业中位对照" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-canvas px-3.5 py-2 text-xs">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-medium text-secondary">自动同业中位{qfQuery.data?.sector_etf ?? row.sector_context.sector_etf ? ` (${qfQuery.data?.sector_etf ?? row.sector_context.sector_etf})` : ''}</span>
            {qfQuery.isPending ? <span className="text-muted">正在加载同业中位…</span>
              : peerComps.length > 0 ? peerComps.map((c) => (
                <span key={c.label}>
                  {c.label} <strong className="font-mono text-primary">{c.subj}</strong> vs 中位 <strong className="font-mono text-primary">{c.med}</strong>{' '}
                  {c.diff != null && <span className={cn('font-mono font-medium', c.diff <= -10 ? 'text-pos' : c.diff >= 20 ? 'text-neg' : 'text-secondary')}>({fmtSignedPct(c.diff, 0)})</span>}
                </span>
              )) : row.peer_median_multiple != null ? (
                <span>{prim.label} <strong className="font-mono text-primary">{prim.formatted}</strong> vs 同业中位 <strong className="font-mono text-primary">{fmtMult(row.peer_median_multiple, prim.metric === 'pe' ? 1 : 2)}</strong>{row.vs_peer_pct != null && <span className="ml-1 font-mono text-secondary">({fmtSignedPct(row.vs_peer_pct, 0)})</span>}</span>
              ) : <span className="text-muted">暂无自动同业中位样本</span>}
          </div>
          {autoPeers.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {autoPeers.slice(0, 5).map((p) => (
                <button key={p.symbol} type="button" onClick={() => onInspectPeer(p.symbol)} className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-xs text-secondary hover:border-border-strong hover:text-primary">{p.symbol}</button>
              ))}
            </div>
          )}
        </div>
      </section>

      <section aria-label="二、基本面变好还是变坏？" className="tb-glass flex flex-col gap-3 rounded-xl p-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-heading font-semibold text-primary">二、基本面变好还是变坏？</h3>
          <span className="text-xs text-secondary">
            毛利率趋势 <strong className="text-primary">{row.quality_4q.gross_margin_trend ?? '—'}</strong> · TTM CFO/净利 <strong className="font-mono text-primary">{fmtMult(row.quality_4q.ttm_cfo_to_net_income, 2)}</strong> · 营收 YoY <strong className={cn('font-mono', changeColor(row.revenue_yoy_pct))}>{fmtSignedPct(row.revenue_yoy_pct, 1)}</strong>
          </span>
        </div>

        {anomalyFlags.length > 0 && (
          <div role="alert" aria-label="基本面异常红旗" className="flex flex-col gap-1.5 rounded-lg border border-rose-500/35 bg-rose-500/10 px-3.5 py-2.5 text-xs">
            {anomalyFlags.map((flag) => (
              <div key={flag.key} className="flex flex-wrap items-center gap-2">
                <AlertTriangle className={cn('h-3.5 w-3.5 shrink-0', flag.tone === 'neg' ? 'text-neg' : 'text-warn')} aria-hidden="true" />
                <StatusBadge tone={flag.tone}>{flag.label}</StatusBadge><span className="text-primary">{flag.detail}</span>
              </div>
            ))}
          </div>
        )}

        <div aria-label="30d/90d EPS 一致预期修正" className="rounded-lg border border-border bg-canvas p-3.5">
          <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-table font-semibold text-primary">一致预期与 30d / 90d EPS 修正动能</span>
              <StatusBadge tone="neutral">非官方</StatusBadge>
              {row.eps_revisions.fiscal_year_end && <span className="font-mono text-xs text-muted">FY 截至 {row.eps_revisions.fiscal_year_end}</span>}
            </div>
            <span className="text-xs text-muted">{row.analysts_eps != null ? `${row.analysts_eps} 位分析师` : '分析师数 —'}{row.estimates_source ? ` · ${row.estimates_source}` : ''}</span>
          </div>
          <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
            <div className="rounded-md border border-border bg-surface/70 p-2.5">
              <div className="text-xs text-secondary">EPS 预期 (FY1 / FY2)</div>
              <div className="mt-1 font-mono text-body font-semibold text-primary">{row.eps_fy1 != null ? `$${row.eps_fy1.toFixed(2)}` : '—'} <span className="text-muted">/</span> {row.eps_fy2 != null ? `$${row.eps_fy2.toFixed(2)}` : '—'}</div>
              <div className="mt-1 text-xs text-muted">TTM {row.eps_ttm != null ? `$${row.eps_ttm.toFixed(2)}` : '—'} · Fwd PE {fmtMult(row.forward_pe_fy1)} / {fmtMult(row.forward_pe_fy2)}</div>
            </div>
            {([{ label: '30 日 EPS 修正', win: row.eps_revisions.rev_30d }, { label: '90 日 EPS 修正', win: row.eps_revisions.rev_90d }] as const).map(({ label, win }) => (
              <div key={label} className="rounded-md border border-border bg-surface/70 p-2.5">
                <div className="flex items-center justify-between gap-2"><span className="text-xs text-secondary">{label}</span>{win.direction && <StatusBadge tone={REVISION_TONE[win.direction] ?? 'neutral'}>{win.direction}</StatusBadge>}</div>
                <div className={cn('mt-1 font-mono text-body font-semibold', changeColor(win.change_pct))}>{fmtSignedPct(win.change_pct, 1)}</div>
                <div className="mt-1 text-xs text-muted">{win.baseline_eps != null && win.current_eps != null ? `${win.baseline_date ?? '基准'} $${win.baseline_eps.toFixed(2)} → $${win.current_eps.toFixed(2)}` : '暂无基线快照'}</div>
              </div>
            ))}
          </div>
          <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs text-secondary">
            <span>TTM 营收 <strong className="font-mono text-primary">{fmtBillions(row.revenue_ttm)}</strong> · 毛利率 <strong className="font-mono text-primary">{fmtPct(row.gross_margin_ttm_pct, 1)}</strong> · TTM FCF <strong className="font-mono text-primary">{fmtBillions(row.fcf_ttm)}</strong> · {row.net_cash != null && row.net_cash > 0 ? <>净现金 <strong className="font-mono text-pos">{fmtBillions(row.net_cash)}</strong></> : <>净债务 <strong className="font-mono text-primary">{fmtBillions(row.net_debt)}</strong></>}</span>
            {row.eps_revisions.note && <span className="text-muted">{normalizeFundamentalsHint(row.eps_revisions.note)}</span>}
          </div>
        </div>

        <QuarterlyQualityBars quarters={row.quality_4q.quarters} />
        <DataTable ariaLabel="近 4 季财务质检表" columns={QUARTER_COLS} rows={row.quality_4q.quarters} getRowKey={(q) => q.date} stickyHeader={false} emptyMessage="暂无季度 SEC EDGAR 明细（待执行 CLI: tb data sync-fundamentals 同步）" />
      </section>

      <section aria-label="三、到我的观察触发点了吗？" className="tb-glass flex flex-col gap-3 rounded-xl p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-heading font-semibold text-primary">三、到我的观察触发点了吗？</h3>
          <StatusBadge tone={earn.tone}>财报窗口 {earn.text}</StatusBadge>
        </div>

        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          <div aria-label="观察触发点" className="flex flex-col gap-2 rounded-lg border border-border bg-canvas p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary"><Target className="h-4 w-4 text-info" aria-hidden="true" />观察触发点</span>
              <StatusBadge tone={firedCount > 0 ? 'warn' : triggers.length > 0 ? 'neutral' : 'stale'}>{firedCount > 0 ? `已触发 ${firedCount}/${triggers.length}` : triggers.length > 0 ? `监控中 ${triggers.length} 条` : '0 条'}</StatusBadge>
            </div>
            {triggers.length === 0 ? (
              <p className="py-3 text-xs text-muted">暂未配置客观观察触发点。可通过 <code className="rounded bg-elevated px-1 py-0.5 font-mono text-secondary">tb watchlist trigger add {row.symbol}</code> 添加。</p>
            ) : (
              <ul className="flex flex-col gap-2">
                {triggers.map((t) => {
                  const isEntry = isDownsideEntryTrigger(t)
                  return (
                    <li key={t.id} data-trigger-state={t.triggered ? 'fired' : 'armed'} className={cn('flex flex-col gap-1 rounded-md border px-3 py-2 text-xs', t.triggered ? (isEntry ? 'border-emerald-500/40 bg-emerald-500/12' : 'border-amber-500/40 bg-amber-500/12') : 'border-border bg-surface/60')}>
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2"><StatusBadge tone={t.triggered ? (isEntry ? 'pos' : 'warn') : 'neutral'}>{t.triggered ? '● 已触发' : '○ 监控中'}</StatusBadge><span className="font-mono font-semibold text-primary">{formatTriggerRule(t)}</span></div>
                        <span className="font-mono text-secondary">当前 {formatTriggerMetricValue(t.metric, t.current_value)}</span>
                      </div>
                      {t.note && <p className="text-xs text-secondary">{t.note}</p>}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>

          <div aria-label="GrokBot 个股近期新闻催化" className="flex flex-col gap-2 rounded-lg border border-border bg-canvas p-3.5">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary"><Newspaper className="h-4 w-4 text-info" aria-hidden="true" />GrokBot 个股近期新闻催化</span>
              <StatusBadge tone={briefs.length > 0 ? 'info' : 'stale'}>{briefs.length} 条</StatusBadge>
            </div>
            {briefs.length === 0 ? (
              <p className="py-3 text-xs text-muted">近 14 日暂无 GrokBot 个股催化简报。外部采集器推送结构化简报后将自动呈现。</p>
            ) : (
              <ul className="flex flex-col gap-2">
                {briefs.map((b) => {
                  const sLabel = b.sentiment > 0 ? '偏多' : b.sentiment < 0 ? '偏空' : '中性'
                  return (
                    <li key={b.id} className="flex flex-col gap-1 rounded-md border border-border bg-surface/60 px-3 py-2 text-xs">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <span className={cn('h-2 w-2 shrink-0 rounded-full', b.sentiment > 0 ? 'bg-emerald-400' : b.sentiment < 0 ? 'bg-rose-400' : 'bg-slate-400')} aria-label={sLabel} title={sLabel} />
                          <StatusBadge tone={b.importance >= 3 ? 'warn' : 'neutral'}>{CATALYST_LABELS[b.catalyst_type] ?? b.catalyst_type}</StatusBadge>
                          <span className="text-muted">{b.source_name}</span>
                        </div>
                        <span className="font-mono text-muted">{b.published_at.slice(0, 10)}</span>
                      </div>
                      {isSafeHttpsUrl(b.source_url) ? <a href={b.source_url} target="_blank" rel="noopener noreferrer" className="font-medium text-primary hover:text-info hover:underline">{b.title} ↗</a> : <span className="font-medium text-primary">{b.title}</span>}
                      {b.summary && <p className="line-clamp-2 text-xs text-secondary">{b.summary}</p>}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
        </div>
      </section>
    </article>
  )
}
