import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowUpRight,
  CalendarClock,
  CheckCircle2,
  FileText,
  HelpCircle,
  Layers,
  RotateCcw,
  X,
} from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import {
  type QuickFactCheckupChipModel,
  type QuickFactResponse,
  type QuickFactValuationBandModel,
  quickFactQuery,
} from '@/api/quickFactQueries'
import {
  type MomentumScreen,
  momentumQuery,
  type ValuationScreen,
  valuationQuery,
} from '@/api/queries'
import { changeColor, price } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { cn } from '@/lib/utils'

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v))
}

function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v.toFixed(digits)}%`
}

function fmtMult(v: number | null | undefined, metric?: string): string {
  if (v == null || !Number.isFinite(v)) return '—'
  const lower = (metric ?? '').toLowerCase()
  const digits = lower.includes('pb') || lower.includes('ps') || lower.includes('ev') ? 2 : 1
  return `${v.toFixed(digits)}x`
}

function kindMeta(rawKind: string | undefined): { label: string; cls: string } {
  const k = (rawKind ?? '').toLowerCase()
  if (k === 'etf') {
    return { label: 'ETF', cls: 'border-sky-500/28 bg-sky-500/14 text-sky-300' }
  }
  if (k === 'basket' || k === 'theme_basket') {
    return { label: 'Basket', cls: 'border-violet-500/28 bg-violet-500/14 text-violet-300' }
  }
  if (k === 'index') {
    return { label: 'Index', cls: 'border-amber-500/28 bg-amber-500/14 text-amber-300' }
  }
  return { label: 'Stock', cls: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300' }
}

const CHIP_STYLE: Record<QuickFactCheckupChipModel['status'], { card: string; badge: string; label: string }> = {
  pass: {
    card: 'border-emerald-500/25 bg-emerald-500/8',
    badge: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300',
    label: '通过',
  },
  warn: {
    card: 'border-amber-500/28 bg-amber-500/10',
    badge: 'border-amber-500/28 bg-amber-500/14 text-amber-300',
    label: '需警惕',
  },
  na: {
    card: 'border-border bg-inset/80',
    badge: 'border-border-strong bg-elevated text-muted-foreground',
    label: 'N/A',
  },
}

function buildBandGeometry(band: QuickFactValuationBandModel) {
  const { current, p20, p50, p80 } = band
  if (p20 == null || p50 == null || p80 == null || p80 <= p20) return null
  const pts = [p20, p50, p80]
  if (current != null && Number.isFinite(current)) pts.push(current)
  const lo = Math.min(...pts) * 0.9
  const hi = Math.max(...pts) * 1.1
  const span = Math.max(1e-6, hi - lo)
  const pct = (v: number) => clamp(((v - lo) / span) * 100, 2, 98)
  return {
    p20Pct: pct(p20),
    p50Pct: pct(p50),
    p80Pct: pct(p80),
    currPct: current != null && Number.isFinite(current) ? pct(current) : null,
  }
}

// Overlay QuickFactDrawer sits above docked page inspectors (50) and ResearchDrawer (70), below Popover (80) & Palette (100).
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
  const q = useQuery({
    ...quickFactQuery(symbol ?? ''),
    enabled: Boolean(symbol),
  })

  // Optional zero-network fallback from already-cached Momentum/Valuation screens when endpoint returns null/404.
  // Strictly avoids cross-metric substitution: only populates exact same-definition fields, leaving others null (`—`).
  const cachedFallback = useMemo<QuickFactResponse | null>(() => {
    if (!symbol) return null
    const upper = symbol.toUpperCase()
    const valData = queryClient.getQueryData<ValuationScreen>(valuationQuery().queryKey)
    const valRow = valData?.rows.find((r) => r.symbol.toUpperCase() === upper)
    const momData = queryClient.getQueryData<MomentumScreen>(momentumQuery.queryKey)
    const momRow = momData?.candidates.find((c) => c.symbol.toUpperCase() === upper)
    if (!valRow && !momRow) return null

    const closePrice = valRow?.price ?? momRow?.close ?? null
    const ema20 = momRow?.ema20 ?? null
    const vsEma20Pct =
      closePrice != null &&
      ema20 != null &&
      Number.isFinite(closePrice) &&
      Number.isFinite(ema20) &&
      ema20 > 0
        ? (closePrice / ema20 - 1) * 100
        : null

    const primaryBand = valRow?.price_bands?.bands?.find((b) => b.is_primary && !b.suppressed) ?? null
    const bandMetricLabel = (metric: string): string => {
      if (metric === 'pb') return 'PB'
      if (metric === 'ps') return 'PS'
      if (metric === 'ev_sales') return 'EV/Sales'
      if (metric === 'normalized_pe') return 'Norm PE'
      return 'PE'
    }
    const valuationBand: QuickFactValuationBandModel | null =
      primaryBand &&
      primaryBand.p20_multiple != null &&
      primaryBand.median_multiple != null &&
      primaryBand.p80_multiple != null
        ? {
            metric: bandMetricLabel(primaryBand.metric),
            current: primaryBand.current_multiple,
            p20: primaryBand.p20_multiple,
            p50: primaryBand.median_multiple,
            p80: primaryBand.p80_multiple,
            band_pct: primaryBand.percentile_5y,
          }
        : valRow?.active_model === 'growth' &&
            valRow.pe_5y &&
            valRow.pe_5y.p20 != null &&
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
        vs_ema20_pct: vsEma20Pct,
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
    }
  }, [queryClient, symbol])

  if (!symbol) return null

  const isLiveLoaded = q.data != null
  const isUsingCachedPreview = !isLiveLoaded && cachedFallback != null
  const isLiveError = q.isError
  const isLiveLoading = q.isPending
  const liveErrorMessage = q.error instanceof Error ? q.error.message : '实时速览读取失败'
  const fact = q.data ?? cachedFallback
  const kind = kindMeta(fact?.kind)
  const tech = fact?.technicals
  const checkupChips = fact?.checkup_chips ?? []
  const valBand = fact?.valuation_band ?? null
  const bandGeom = valBand ? buildBandGeometry(valBand) : null
  const rdcf = fact?.reverse_dcf ?? null
  const rdcfGap =
    rdcf &&
    rdcf.implied_growth_pct != null &&
    Number.isFinite(rdcf.implied_growth_pct) &&
    rdcf.rev_cagr_3y_pct != null &&
    Number.isFinite(rdcf.rev_cagr_3y_pct)
      ? rdcf.implied_growth_pct - rdcf.rev_cagr_3y_pct
      : null
  const autoPeers = fact?.auto_peers ?? []
  const earningsDays = fact?.earnings_countdown_days ?? null
  const isStockLike = (fact?.kind ?? 'stock').toLowerCase() === 'stock'

  return (
    <>
      <div
        aria-hidden="true"
        data-testid="quick-fact-scrim"
        onClick={onClose}
        className="fixed inset-0 z-[44] bg-black/65 backdrop-blur-[2px]"
      />
      <aside
        aria-label={`标的速览 ${symbol}`}
        className="fixed inset-y-0 right-0 z-[45] flex w-[540px] max-w-[94vw] flex-col border-l border-border-strong bg-elevated text-foreground shadow-2xl"
      >
        {/* 1. Ticker Header */}
        <header className="flex flex-col gap-2 border-b border-border bg-surface px-4 py-3">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-mono text-base font-semibold tracking-tight text-foreground">
                  {fact?.symbol ?? symbol}
                </span>
                <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', kind.cls)}>
                  {kind.label}
                </span>
                {fact?.has_dossier && (
                  <span className="inline-flex items-center gap-0.5 rounded border border-sky-500/28 bg-sky-500/14 px-1.5 py-0 text-[10px] font-medium text-sky-300">
                    <FileText className="h-2.5 w-2.5" aria-hidden="true" />
                    <span>已建档</span>
                  </span>
                )}
                {fact?.sector_etf && (
                  <Link
                    to={`/market?tab=breadth_sectors&symbol=${encodeURIComponent(fact.sector_etf)}`}
                    onClick={onClose}
                    title={`跳转板块轮动查看 ${fact.sector_etf}`}
                    className="inline-flex items-center gap-0.5 rounded border border-border-strong bg-inset px-1.5 py-0 font-mono text-[10px] text-sky-300 transition-colors hover:border-sky-400/50 hover:bg-hover"
                  >
                    <span>板块 {fact.sector_etf}</span>
                    <ArrowUpRight className="h-2.5 w-2.5" aria-hidden="true" />
                  </Link>
                )}
                {earningsDays != null && (
                  <span
                    className={cn(
                      'inline-flex items-center gap-0.5 rounded border px-1.5 py-0 text-[10px] font-medium tabular-nums',
                      earningsDays <= 7
                        ? 'border-rose-500/28 bg-rose-500/14 text-rose-300'
                        : earningsDays <= 14
                          ? 'border-amber-500/28 bg-amber-500/14 text-amber-300'
                          : 'border-border bg-inset text-muted-foreground',
                    )}
                  >
                    <CalendarClock className="h-2.5 w-2.5" aria-hidden="true" />
                    <span>{earningsDays === 0 ? '今日财报' : `财报 ${earningsDays}天`}</span>
                  </span>
                )}
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                <span className="truncate">{fact?.name ?? '只读上下文标的速览'}</span>
                {fact?.as_of && <span className="font-mono text-[10px] tabular-nums">截至 {fact.as_of}</span>}
                {isUsingCachedPreview && (
                  <span className="rounded border border-amber-500/28 bg-amber-500/12 px-1.5 py-0 text-[10px] text-amber-300">
                    {isLiveLoading ? '缓存预览 · 实时加载中' : isLiveError ? '缓存预览 · 实时异常' : '缓存预览'}
                  </span>
                )}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭标的速览"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded border border-transparent text-muted-foreground transition-colors hover:border-border-strong hover:bg-hover hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          {/* Price + 1D / 1M / 3M Returns Row */}
          {fact && (
            <div className="flex flex-wrap items-baseline justify-between gap-2 rounded-md border border-border bg-inset px-3 py-2 font-mono tabular-nums">
              <div className="flex items-baseline gap-2">
                <span className="text-lg font-semibold text-foreground">{price(fact.price)}</span>
                <span className={cn('text-xs font-medium', changeColor(fact.ret_1d_pct))}>
                  1D {fmtSignedPct(fact.ret_1d_pct, 2)}
                </span>
              </div>
              <div className="flex items-center gap-3 text-[11px]">
                <span className="inline-flex items-baseline gap-1">
                  <span className="text-muted-foreground">1M</span>
                  <span className={cn('font-medium', changeColor(fact.ret_1m_pct))}>
                    {fmtSignedPct(fact.ret_1m_pct, 1)}
                  </span>
                </span>
                <span className="inline-flex items-baseline gap-1">
                  <span className="text-muted-foreground">3M</span>
                  <span className={cn('font-medium', changeColor(fact.ret_3m_pct))}>
                    {fmtSignedPct(fact.ret_3m_pct, 1)}
                  </span>
                </span>
              </div>
            </div>
          )}
        </header>

        {/* Scrollable Body */}
        <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-4 text-xs">
          {isLiveLoading && !fact ? (
            <div role="status" aria-busy="true" className="flex flex-col gap-2.5">
              <div className="h-16 animate-pulse rounded-md border border-border bg-surface" />
              <div className="h-24 animate-pulse rounded-md border border-border bg-surface" />
              <div className="h-20 animate-pulse rounded-md border border-border bg-surface" />
            </div>
          ) : isLiveError && !fact ? (
            <div
              role="alert"
              className="flex flex-col gap-2 rounded-md border border-rose-500/28 bg-rose-500/10 p-3.5 leading-relaxed text-rose-200"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-rose-100">{symbol} 实时速览读取失败</span>
                <button
                  type="button"
                  onClick={() => void q.refetch()}
                  className="inline-flex items-center gap-1 rounded border border-rose-400/40 bg-rose-500/18 px-2 py-0.5 text-[11px] font-medium text-rose-100 transition-colors hover:bg-rose-500/28"
                >
                  <RotateCcw className="h-3 w-3" aria-hidden="true" />
                  <span>重试</span>
                </button>
              </div>
              <p className="text-[11px] text-rose-200/90">{liveErrorMessage}</p>
            </div>
          ) : !fact ? (
            <div className="rounded-md border border-dashed border-border-strong bg-surface p-3.5 leading-relaxed text-muted-foreground">
              <p className="font-medium text-foreground">暂无 {symbol} 速览快照</p>
              <p className="mt-1 text-[11px]">
                当前后端尚未返回 <code className="font-mono text-foreground">{symbol}</code> 的速览数据（可能未入库日线或接口待同步）。可直接打开估值事实工作台查询完整财报与历史倍数。
              </p>
            </div>
          ) : (
            <>
              {/* 2. Technical Levels Strip */}
              <section aria-label="量价技术位" className="rounded-md border border-border bg-surface p-3">
                <div className="mb-2 flex items-center justify-between text-[11px]">
                  <span className="font-medium text-foreground">量价技术位与波动</span>
                  <div className="flex items-center gap-2">
                    {isUsingCachedPreview && isLiveLoading && (
                      <span className="text-[10px] text-muted-foreground">实时均线与涨跌加载中…</span>
                    )}
                    {tech?.vs_ema20_pct != null && (
                      <span className={cn('font-mono tabular-nums', changeColor(tech.vs_ema20_pct))}>
                        较 20EMA {fmtSignedPct(tech.vs_ema20_pct, 1)}
                      </span>
                    )}
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-5 font-mono tabular-nums">
                  <div className="rounded border border-border bg-inset px-2 py-1.5">
                    <div className="font-sans text-[10px] text-muted-foreground">20EMA</div>
                    <div className="mt-0.5 text-xs font-semibold text-foreground">{price(tech?.ema20)}</div>
                    <div className={cn('text-[10px]', changeColor(tech?.vs_ema20_pct))}>
                      {tech?.vs_ema20_pct != null ? fmtSignedPct(tech.vs_ema20_pct, 1) : '—'}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-inset px-2 py-1.5">
                    <div className="font-sans text-[10px] text-muted-foreground">50MA</div>
                    <div className="mt-0.5 text-xs font-semibold text-foreground">{price(tech?.ma50)}</div>
                    <div className="text-[10px] text-muted-foreground">中期均线</div>
                  </div>
                  <div className="rounded border border-border bg-inset px-2 py-1.5">
                    <div className="font-sans text-[10px] text-muted-foreground">200MA</div>
                    <div className="mt-0.5 text-xs font-semibold text-foreground">{price(tech?.ma200)}</div>
                    <div className="text-[10px] text-muted-foreground">长期趋势</div>
                  </div>
                  <div className="rounded border border-border bg-inset px-2 py-1.5">
                    <div className="font-sans text-[10px] text-muted-foreground">ATR14%</div>
                    <div className="mt-0.5 text-xs font-semibold text-foreground">
                      {fmtPct(tech?.atr14_pct, 2)}
                    </div>
                    <div className="text-[10px] text-muted-foreground">日均波幅</div>
                  </div>
                  <div className="rounded border border-border bg-inset px-2 py-1.5">
                    <div className="font-sans text-[10px] text-muted-foreground">52W 回撤</div>
                    <div
                      className={cn(
                        'mt-0.5 text-xs font-semibold',
                        tech?.dd_52w_pct != null && tech.dd_52w_pct <= -15
                          ? 'text-neg'
                          : tech?.dd_52w_pct != null && tech.dd_52w_pct <= -5
                            ? 'text-warn'
                            : 'text-foreground',
                      )}
                    >
                      {fmtSignedPct(tech?.dd_52w_pct, 1)}
                    </div>
                    <div className="text-[10px] text-muted-foreground">距高点</div>
                  </div>
                </div>
              </section>

              {/* 3. Forensic Checkup Chips */}
              <section aria-label="财务排雷速检" className="rounded-md border border-border bg-surface p-3">
                <div className="mb-2 flex items-center justify-between text-[11px]">
                  <span className="font-medium text-foreground">客观财务排雷</span>
                  <span className="text-[10px] text-muted-foreground">
                    {isLiveLoaded && checkupChips.length > 0
                      ? `${checkupChips.length} 项自动事实`
                      : isLiveLoading
                        ? '实时加载中…'
                        : isLiveError
                          ? '加载失败'
                          : isUsingCachedPreview
                            ? '缓存预览（无排雷明细）'
                            : isStockLike
                              ? '暂无 SEC 季报明细'
                              : '非 SEC 财报标的'}
                  </span>
                </div>
                {isLiveLoaded && checkupChips.length > 0 ? (
                  <div className="grid grid-cols-1 gap-1.5">
                    {checkupChips.map((chip) => {
                      const st = CHIP_STYLE[chip.status] ?? CHIP_STYLE.na
                      return (
                        <div
                          key={chip.key}
                          className={cn('flex items-start justify-between gap-2 rounded border px-2.5 py-2', st.card)}
                        >
                          <div className="min-w-0">
                            <div className="font-medium text-foreground">{chip.label}</div>
                            <div className="mt-0.5 text-[11px] leading-snug text-slate-300 tabular-nums">
                              {chip.summary}
                            </div>
                          </div>
                          <span
                            className={cn(
                              'inline-flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap',
                              st.badge,
                            )}
                          >
                            {chip.status === 'pass' ? (
                              <CheckCircle2 className="h-2.5 w-2.5" aria-hidden="true" />
                            ) : chip.status === 'warn' ? (
                              <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
                            ) : (
                              <HelpCircle className="h-2.5 w-2.5" aria-hidden="true" />
                            )}
                            <span>{st.label}</span>
                          </span>
                        </div>
                      )
                    })}
                  </div>
                ) : isLiveLoading ? (
                  <div role="status" aria-busy="true" className="flex flex-col gap-1.5">
                    <div className="h-10 animate-pulse rounded border border-border bg-inset" />
                    <div className="h-10 animate-pulse rounded border border-border bg-inset" />
                    <p className="text-[11px] text-muted-foreground">正在拉取实时 SEC 财报排雷与同业对比…</p>
                  </div>
                ) : isLiveError ? (
                  <div
                    role="alert"
                    className="flex items-center justify-between gap-2 rounded border border-rose-500/28 bg-rose-500/10 px-2.5 py-2 text-[11px] text-rose-200"
                  >
                    <span className="min-w-0">实时排雷与量价速览读取失败（{liveErrorMessage}），下方估值/DCF 仅展示缓存预览。</span>
                    <button
                      type="button"
                      onClick={() => void q.refetch()}
                      className="inline-flex shrink-0 items-center gap-1 rounded border border-rose-400/40 bg-rose-500/18 px-2 py-0.5 text-[11px] font-medium text-rose-100 transition-colors hover:bg-rose-500/28"
                    >
                      <RotateCcw className="h-3 w-3" aria-hidden="true" />
                      <span>重试</span>
                    </button>
                  </div>
                ) : isUsingCachedPreview ? (
                  <p className="rounded border border-dashed border-border bg-inset px-2.5 py-2 text-[11px] text-muted-foreground">
                    实时速览接口未返回该标的排雷明细，下方仅展示已缓存的估值与技术位预览。
                  </p>
                ) : (
                  <p className="rounded border border-dashed border-border bg-inset px-2.5 py-2 text-[11px] text-muted-foreground">
                    {isStockLike
                      ? '暂无 SEC EDGAR 季报排雷明细，上方已提供量价均线与 52W 回撤快照。'
                      : 'ETF / 指数篮子无 SEC 单体财报排雷项，上方展示量价技术面与相对走势。'}
                  </p>
                )}
              </section>

              {/* 4. 5Y Historical Valuation Price Band Bar */}
              {valBand && (
                <section aria-label="5Y 历史估值分位带" className="rounded-md border border-border bg-surface p-3 tabular-nums">
                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                    <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                      <span>5Y 历史估值分位带（{valBand.metric}）</span>
                      {isUsingCachedPreview && (
                        <span className="rounded border border-amber-500/25 bg-amber-500/10 px-1 py-0 text-[9px] font-normal text-amber-300">
                          缓存预览
                        </span>
                      )}
                    </span>
                    <div className="flex items-center gap-1.5 font-mono text-[11px]">
                      <span className="font-semibold text-foreground">
                        当前 {fmtMult(valBand.current, valBand.metric)}
                      </span>
                      {valBand.band_pct != null && (
                        <span
                          className={cn(
                            'rounded border px-1.5 py-0 text-[10px] font-medium',
                            valBand.band_pct >= 80
                              ? 'border-rose-500/28 bg-rose-500/14 text-rose-300'
                              : valBand.band_pct <= 20
                                ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
                                : 'border-sky-500/28 bg-sky-500/14 text-sky-300',
                          )}
                        >
                          5Y {fmtPct(valBand.band_pct, 0)}
                        </span>
                      )}
                    </div>
                  </div>

                  {bandGeom ? (
                    <div className="mt-2.5 rounded border border-border bg-inset px-3 py-2.5">
                      <div className="grid grid-cols-3 gap-2 font-mono text-[11px]">
                        <div>
                          <div className="font-sans text-[10px] text-muted-foreground">P20</div>
                          <div className="font-semibold text-pos">{fmtMult(valBand.p20, valBand.metric)}</div>
                        </div>
                        <div className="text-center">
                          <div className="font-sans text-[10px] text-muted-foreground">P50 中位</div>
                          <div className="font-semibold text-slate-300">{fmtMult(valBand.p50, valBand.metric)}</div>
                        </div>
                        <div className="text-right">
                          <div className="font-sans text-[10px] text-muted-foreground">P80</div>
                          <div className="font-semibold text-neg">{fmtMult(valBand.p80, valBand.metric)}</div>
                        </div>
                      </div>
                      <div className="relative mt-2.5 flex h-5 items-center">
                        <div className="h-1.5 w-full rounded-full bg-hover" />
                        <div
                          className="absolute h-2 rounded-full bg-sky-500/25 ring-1 ring-sky-400/25"
                          style={{
                            left: `${bandGeom.p20Pct}%`,
                            width: `${Math.max(2, bandGeom.p80Pct - bandGeom.p20Pct)}%`,
                          }}
                        />
                        <div
                          className="absolute h-3.5 w-[2px] -translate-x-1/2 bg-sky-400"
                          style={{ left: `${bandGeom.p50Pct}%` }}
                          title={`P50 ${fmtMult(valBand.p50, valBand.metric)}`}
                        />
                        {bandGeom.currPct != null && (
                          <div
                            className="absolute h-3 w-3 -translate-x-1/2 rounded-full border-2 border-surface bg-foreground ring-1 ring-slate-200/50 shadow"
                            style={{ left: `${bandGeom.currPct}%` }}
                            title={`当前 ${fmtMult(valBand.current, valBand.metric)}`}
                          />
                        )}
                      </div>
                    </div>
                  ) : (
                    <p className="mt-1.5 text-[11px] text-muted-foreground">5Y 分位样本不足，暂无法绘制区间轨。</p>
                  )}
                </section>
              )}

              {/* 5. Compact Reverse DCF Implied Growth vs 3Y Revenue CAGR */}
              {rdcf && (rdcf.implied_growth_pct != null || rdcf.rev_cagr_3y_pct != null) && (
                <section
                  aria-label="反向 DCF 隐含增速对照"
                  className="rounded-md border border-border bg-surface p-3 tabular-nums"
                >
                  <div className="mb-2 flex items-center justify-between text-[11px]">
                    <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                      <span>反向 DCF 隐含增速 vs 3Y 营收 CAGR</span>
                      {isUsingCachedPreview && (
                        <span className="rounded border border-amber-500/25 bg-amber-500/10 px-1 py-0 text-[9px] font-normal text-amber-300">
                          缓存预览
                        </span>
                      )}
                    </span>
                    <span className="text-[10px] text-muted-foreground">次级参考</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 font-mono">
                    <div className="rounded border border-border bg-inset px-2.5 py-2">
                      <div className="font-sans text-[10px] text-muted-foreground">隐含起步增速</div>
                      <div className="mt-0.5 text-sm font-semibold text-foreground">
                        {fmtPct(rdcf.implied_growth_pct, 1)}
                      </div>
                    </div>
                    <div className="rounded border border-border bg-inset px-2.5 py-2">
                      <div className="font-sans text-[10px] text-muted-foreground">3Y 营收 CAGR</div>
                      <div className="mt-0.5 text-sm font-semibold text-foreground">
                        {fmtPct(rdcf.rev_cagr_3y_pct, 1)}
                      </div>
                    </div>
                    <div className="rounded border border-border bg-inset px-2.5 py-2">
                      <div className="font-sans text-[10px] text-muted-foreground">预期差</div>
                      <div
                        className={cn(
                          'mt-0.5 text-sm font-semibold',
                          rdcfGap == null
                            ? 'text-muted-foreground'
                            : rdcfGap <= 0
                              ? 'text-pos'
                              : rdcfGap <= 5
                                ? 'text-warn'
                                : 'text-neg',
                        )}
                      >
                        {rdcfGap != null ? `${rdcfGap > 0 ? '+' : ''}${rdcfGap.toFixed(1)}pp` : '—'}
                      </div>
                    </div>
                  </div>
                </section>
              )}

              {/* 6. Auto-Peers Quick Strip */}
              {autoPeers.length > 0 && (
                <section aria-label="同业速切" className="rounded-md border border-border bg-surface p-3">
                  <div className="mb-2 flex items-center justify-between text-[11px]">
                    <span className="inline-flex items-center gap-1 font-medium text-foreground">
                      <Layers className="h-3 w-3 text-info" aria-hidden="true" />
                      <span>自动同业速览（点击切换）</span>
                    </span>
                    <span className="text-[10px] text-muted-foreground tabular-nums">{autoPeers.length} 只</span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {autoPeers.map((peer) => (
                      <button
                        key={peer.symbol}
                        type="button"
                        onClick={() => onSelectSymbol?.(peer.symbol)}
                        title={peer.name ? `${peer.symbol} · ${peer.name}（点击切换速览）` : `切换至 ${peer.symbol}`}
                        className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-inset px-2 py-1 font-mono text-[11px] tabular-nums transition-colors hover:border-sky-400/50 hover:bg-hover"
                      >
                        <span className="font-semibold text-foreground">{peer.symbol}</span>
                        {peer.ret_1m_pct != null && (
                          <span className={cn('text-[10px]', changeColor(peer.ret_1m_pct))}>
                            {fmtSignedPct(peer.ret_1m_pct, 1)}
                          </span>
                        )}
                        {peer.pe != null ? (
                          <span className="text-[10px] text-muted-foreground">PE {peer.pe.toFixed(1)}x</span>
                        ) : peer.ev_sales != null ? (
                          <span className="text-[10px] text-muted-foreground">EV/S {peer.ev_sales.toFixed(2)}x</span>
                        ) : null}
                      </button>
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>

        {/* 7. Footer Actions */}
        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-surface px-4 py-3">
          <Link
            to={`/valuation?symbols=${encodeURIComponent(symbol)}&symbol=${encodeURIComponent(symbol)}`}
            onClick={onClose}
            className="inline-flex h-8 items-center gap-1.5 rounded-md bg-sky-500 px-3 text-xs font-medium text-canvas transition-colors hover:bg-sky-400"
          >
            <span>打开完整估值事实</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
          <button
            type="button"
            onClick={onClose}
            className="inline-flex h-8 items-center rounded-md border border-border-strong bg-inset px-3 text-xs text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
          >
            关闭 (Esc)
          </button>
        </footer>
      </aside>
    </>
  )
}
