import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowUpRight, CalendarClock, CheckCircle2, FileText, HelpCircle, Layers, RotateCcw, X } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import {
  type MomentumScreen,
  momentumQuery,
  type QuickFactCheckupChipModel,
  type QuickFactResponse,
  type QuickFactValuationBandModel,
  quickFactQuery,
  type ValuationScreen,
  valuationQuery,
} from '@/api/queries'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))
const fmtPct = (v: number | null | undefined, d = 1, signed = false) =>
  v == null || !Number.isFinite(v) ? '—' : `${signed && v > 0 ? '+' : ''}${v.toFixed(d)}%`
const fmtMult = (v: number | null | undefined, metric?: string) => {
  if (v == null || !Number.isFinite(v)) return '—'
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
const KIND_META: Record<string, { label: string; tone: StatusBadgeTone }> = {
  etf: { label: 'ETF', tone: 'info' },
  basket: { label: 'Basket', tone: 'neutral' },
  theme_basket: { label: 'Basket', tone: 'neutral' },
  index: { label: 'Index', tone: 'warn' },
}
const CHIP_META: Record<QuickFactCheckupChipModel['status'], { tone: StatusBadgeTone; label: string }> = {
  pass: { tone: 'pos', label: '通过' },
  warn: { tone: 'warn', label: '需警惕' },
  na: { tone: 'neutral', label: 'N/A' },
}

function buildBandGeometry(band: QuickFactValuationBandModel) {
  const { current, p20, p50, p80 } = band
  if (p20 == null || p50 == null || p80 == null || p80 <= p20) return null
  const pts = [p20, p50, p80, ...(current != null && Number.isFinite(current) ? [current] : [])]
  const lo = Math.min(...pts) * 0.9
  const span = Math.max(1e-6, Math.max(...pts) * 1.1 - lo)
  const pct = (v: number) => clamp(((v - lo) / span) * 100, 2, 98)
  return { p20Pct: pct(p20), p50Pct: pct(p50), p80Pct: pct(p80), currPct: current != null && Number.isFinite(current) ? pct(current) : null }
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
      : valRow?.active_model === 'growth' && valRow.pe_5y?.p20 != null && valRow.pe_5y.median != null && valRow.pe_5y.p80 != null
        ? { metric: 'PE', current: valRow.pe_5y.current, p20: valRow.pe_5y.p20, p50: valRow.pe_5y.median, p80: valRow.pe_5y.p80, band_pct: valRow.pe_5y.percentile_5y }
        : null

  return {
    symbol: upper,
    name: valRow?.name ?? null,
    kind: 'stock',
    as_of: valRow?.as_of ?? momRow?.as_of ?? null,
    price: closePrice,
    ret_1d_pct: null,
    ret_1m_pct: null,
    ret_3m_pct: null,
    sector_etf: valRow?.sector_context?.sector_etf ?? momRow?.primary_sector ?? null,
    technicals: {
      ema20,
      ma50: null,
      ma200: momRow?.ma200 ?? null,
      atr14_pct: momRow?.atr14_pct ?? null,
      dd_52w_pct: null,
      vs_ema20_pct: closePrice != null && ema20 != null && Number.isFinite(closePrice) && ema20 > 0 ? (closePrice / ema20 - 1) * 100 : null,
    },
    earnings_countdown_days: valRow?.days_to_earnings ?? momRow?.days_to_earnings ?? null,
    has_dossier: false,
    checkup_chips: [],
    valuation_band: valuationBand,
    reverse_dcf: valRow?.reverse_dcf_range?.eligible
      ? { implied_growth_pct: valRow.reverse_dcf_range.base_implied_growth_pct, rev_cagr_3y_pct: valRow.reverse_dcf_range.revenue_cagr_3y_pct }
      : null,
    auto_peers: [],
  }
}

const QUICK_FACT_ESC_PRIORITY = ESC_PRIORITY.INSPECTOR + 25

export function QuickFactDrawer({
  symbol,
  onSelectSymbol,
  onClose,
}: {
  symbol: string | null
  onSelectSymbol?: (symbol: string) => void
  onClose: () => void
}) {
  useEscHandler(QUICK_FACT_ESC_PRIORITY, symbol != null, onClose)

  const queryClient = useQueryClient()
  const q = useQuery({ ...quickFactQuery(symbol ?? ''), enabled: Boolean(symbol) })
  const cachedFallback = useMemo(
    () =>
      buildCachedFallback(
        symbol,
        queryClient.getQueryData<ValuationScreen>(valuationQuery().queryKey),
        queryClient.getQueryData<MomentumScreen>(momentumQuery.queryKey),
      ),
    [queryClient, symbol],
  )

  if (!symbol) return null

  const isLiveLoaded = q.data != null
  const isCached = !isLiveLoaded && cachedFallback != null
  const liveErr = q.error instanceof Error ? q.error.message : '实时速览读取失败'
  const fact = q.data ?? cachedFallback
  const kind = KIND_META[(fact?.kind ?? '').toLowerCase()] ?? { label: 'Stock', tone: 'pos' as StatusBadgeTone }
  const tech = fact?.technicals
  const checkupChips = fact?.checkup_chips ?? []
  const valBand = fact?.valuation_band ?? null
  const bandGeom = valBand ? buildBandGeometry(valBand) : null
  const rdcf = fact?.reverse_dcf ?? null
  const rdcfGap = rdcf?.implied_growth_pct != null && rdcf.rev_cagr_3y_pct != null ? rdcf.implied_growth_pct - rdcf.rev_cagr_3y_pct : null
  const autoPeers = fact?.auto_peers ?? []
  const earningsDays = fact?.earnings_countdown_days ?? null
  const isStockLike = (fact?.kind ?? 'stock').toLowerCase() === 'stock'

  const techItems = [
    { label: '20EMA', val: price(tech?.ema20), sub: fmtPct(tech?.vs_ema20_pct, 1, true), subCls: changeColor(tech?.vs_ema20_pct) },
    { label: '50MA', val: price(tech?.ma50), sub: '中期均线', subCls: 'text-muted' },
    { label: '200MA', val: price(tech?.ma200), sub: '长期趋势', subCls: 'text-muted' },
    { label: 'ATR14%', val: fmtPct(tech?.atr14_pct, 2), sub: '日均波幅', subCls: 'text-muted' },
    {
      label: '52W 回撤',
      val: fmtPct(tech?.dd_52w_pct, 1, true),
      valCls: tech?.dd_52w_pct != null && tech.dd_52w_pct <= -15 ? 'text-neg' : tech?.dd_52w_pct != null && tech.dd_52w_pct <= -5 ? 'text-warn' : 'text-primary',
      sub: '距高点',
      subCls: 'text-muted',
    },
  ]

  return (
    <>
      <div aria-hidden="true" data-testid="quick-fact-scrim" onClick={onClose} className="fixed inset-0 z-[44] bg-black/65 backdrop-blur-[2px]" />
      <aside
        aria-label={`标的速览 ${symbol}`}
        className="fixed inset-y-0 right-0 z-[45] flex w-[540px] max-w-[94vw] flex-col border-l border-border-strong bg-elevated text-primary shadow-2xl"
      >
        <header className="flex flex-col gap-3 border-b border-border bg-surface px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-lg font-semibold tracking-tight text-primary">{fact?.symbol ?? symbol}</span>
                <StatusBadge tone={kind.tone}>{kind.label}</StatusBadge>
                {fact?.has_dossier && (
                  <StatusBadge tone="info">
                    <FileText className="h-3 w-3" aria-hidden="true" />
                    <span>已建档</span>
                  </StatusBadge>
                )}
                {fact?.sector_etf && (
                  <Link
                    to={`/market?tab=breadth_sectors&symbol=${encodeURIComponent(fact.sector_etf)}`}
                    onClick={onClose}
                    className="inline-flex items-center gap-1 rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs text-info transition-colors hover:bg-hover"
                  >
                    <span>板块 {fact.sector_etf}</span>
                    <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                  </Link>
                )}
                {earningsDays != null && (
                  <StatusBadge tone={earningsDays <= 7 ? 'neg' : earningsDays <= 14 ? 'warn' : 'neutral'}>
                    <CalendarClock className="h-3 w-3" aria-hidden="true" />
                    <span>{earningsDays === 0 ? '今日财报' : `财报 ${earningsDays}天`}</span>
                  </StatusBadge>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs text-secondary">
                <span className="truncate">{fact?.name ?? '只读上下文标的速览'}</span>
                {fact?.as_of && <span className="font-mono text-muted tabular-nums">截至 {fact.as_of}</span>}
                {isCached && (
                  <StatusBadge tone="warn">
                    {q.isPending ? '缓存预览 · 实时加载中' : q.isError ? '缓存预览 · 实时异常' : '缓存预览'}
                  </StatusBadge>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭标的速览"
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded text-secondary transition-colors hover:bg-hover hover:text-primary"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          {fact && (
            <div className="flex flex-wrap items-baseline justify-between gap-3 pt-1 tabular-nums">
              <div className="flex items-baseline gap-2.5">
                <span className="text-kpi font-semibold text-primary">{price(fact.price)}</span>
                <span className={cn('font-mono text-table font-medium', changeColor(fact.ret_1d_pct))}>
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
          )}
        </header>

        <div className="min-h-0 flex-1 divide-y divide-border overflow-y-auto px-5 pb-8 text-table">
          {q.isPending && !fact ? (
            <div role="status" aria-busy="true" className="space-y-3 py-4">
              <div className="h-16 animate-pulse rounded-md bg-surface" />
              <div className="h-24 animate-pulse rounded-md bg-surface" />
              <div className="h-20 animate-pulse rounded-md bg-surface" />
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
          ) : !fact ? (
            <div className="py-5 leading-relaxed text-secondary">
              <p className="font-medium text-primary">暂无 {symbol} 速览快照</p>
              <p className="mt-1.5 text-xs text-muted">
                当前后端尚未返回 <code className="font-mono text-primary">{symbol}</code> 的速览数据（可能未入库日线或接口待同步）。可直接打开估值事实工作台查询完整财报与历史倍数。
              </p>
            </div>
          ) : (
            <>
              <section aria-label="量价技术位" className="py-4">
                <div className="mb-2.5 flex items-center justify-between gap-2">
                  <h3 className="text-table font-semibold text-primary">量价技术位与波动</h3>
                  <div className="flex items-center gap-2 text-xs">
                    {isCached && q.isPending && <span className="text-muted">实时均线加载中…</span>}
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
                      <dd className={cn('mt-0.5 font-mono text-body font-semibold text-primary', item.valCls)}>{item.val}</dd>
                      <dd className={cn('text-xs', item.subCls)}>{item.sub}</dd>
                    </div>
                  ))}
                </dl>
              </section>

              <section aria-label="财务排雷速检" className="py-4">
                <div className="mb-2.5 flex items-center justify-between gap-2">
                  <h3 className="text-table font-semibold text-primary">客观财务排雷</h3>
                  <span className="text-xs text-muted">
                    {isLiveLoaded && checkupChips.length > 0
                      ? `${checkupChips.length} 项自动事实`
                      : q.isPending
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
                        <li key={chip.key} className="flex items-start justify-between gap-3 py-2.5 first:pt-0 last:pb-0">
                          <div className="min-w-0">
                            <div className="font-medium text-primary">{chip.label}</div>
                            <div className="mt-0.5 text-xs leading-normal text-secondary tabular-nums">{chip.summary}</div>
                          </div>
                          <StatusBadge tone={meta.tone}>
                            {chip.status === 'pass' ? <CheckCircle2 className="h-3 w-3" aria-hidden="true" /> : chip.status === 'warn' ? <AlertTriangle className="h-3 w-3" aria-hidden="true" /> : <HelpCircle className="h-3 w-3" aria-hidden="true" />}
                            <span>{meta.label}</span>
                          </StatusBadge>
                        </li>
                      )
                    })}
                  </ul>
                ) : q.isPending ? (
                  <div role="status" aria-busy="true" className="space-y-2">
                    <div className="h-9 animate-pulse rounded bg-surface" />
                    <p className="text-xs text-muted">正在拉取实时 SEC 财报排雷与同业对比…</p>
                  </div>
                ) : q.isError ? (
                  <div role="alert" className="flex items-center justify-between gap-3 rounded-md border border-rose-500/30 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-200">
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
                      <span className="font-mono font-semibold text-primary">当前 {fmtMult(valBand.current, valBand.metric)}</span>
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
                          style={{ left: `${bandGeom.p20Pct}%`, width: `${Math.max(2, bandGeom.p80Pct - bandGeom.p20Pct)}%` }}
                        />
                        <div className="absolute h-3.5 w-[2px] -translate-x-1/2 bg-sky-400" style={{ left: `${bandGeom.p50Pct}%` }} />
                        {bandGeom.currPct != null && (
                          <div
                            data-testid="quick-fact-current-dot"
                            className="absolute h-3.5 w-3.5 -translate-x-1/2 rounded-full border-2 border-sky-300 bg-primary ring-4 ring-sky-400/25 shadow-[0_0_12px_rgba(56,189,248,0.85)]"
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
                      <dd className="mt-0.5 font-mono text-base font-semibold text-primary">{fmtPct(rdcf.implied_growth_pct, 1)}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary">3Y 营收 CAGR</dt>
                      <dd className="mt-0.5 font-mono text-base font-semibold text-primary">{fmtPct(rdcf.rev_cagr_3y_pct, 1)}</dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary">预期差</dt>
                      <dd className={cn('mt-0.5 font-mono text-base font-semibold', rdcfGap == null ? 'text-muted' : rdcfGap <= 0 ? 'text-pos' : rdcfGap <= 5 ? 'text-warn' : 'text-neg')}>
                        {rdcfGap != null ? `${rdcfGap > 0 ? '+' : ''}${rdcfGap.toFixed(1)}pp` : '—'}
                      </dd>
                    </div>
                  </dl>
                </section>
              )}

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
                        {peer.ret_1m_pct != null && <span className={changeColor(peer.ret_1m_pct)}>{fmtPct(peer.ret_1m_pct, 1, true)}</span>}
                        {peer.pe != null ? <span className="text-muted">PE {peer.pe.toFixed(1)}x</span> : peer.ev_sales != null ? <span className="text-muted">EV/S {peer.ev_sales.toFixed(2)}x</span> : null}
                      </button>
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>

        <footer className="flex items-center justify-between gap-3 border-t border-border bg-surface/90 px-5 py-3 backdrop-blur-md">
          {isStockLike ? (
            <Link
              to={`/valuation?symbols=${encodeURIComponent(symbol)}&symbol=${encodeURIComponent(symbol)}`}
              onClick={onClose}
              className="inline-flex h-9 items-center gap-1.5 rounded-md bg-sky-500 px-3.5 text-table font-medium text-canvas transition-colors hover:bg-sky-400"
            >
              <span>打开完整估值事实</span>
              <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          ) : (
            <Link
              to="/market?tab=cross_asset"
              onClick={onClose}
              className="inline-flex h-9 items-center gap-1.5 rounded-md bg-sky-500 px-3.5 text-table font-medium text-canvas transition-colors hover:bg-sky-400"
            >
              <span>在跨资产记分牌查看</span>
              <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          )}
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-9 items-center rounded-md border border-border-strong bg-canvas px-3.5 text-table text-secondary transition-colors hover:bg-hover hover:text-primary"
          >
            关闭 (Esc)
          </button>
        </footer>
      </aside>
    </>
  )
}
