import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { type Period, type SectorDetail, sectorQuery } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { Inspector, Segmented, SortHeader } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { money, percent, ratio } from '@/lib/format'
import { cn } from '@/lib/utils'
import { strength, TREND_STYLE } from './sectorStyles'

type HoldingRow = SectorDetail['holdings'][number]
type HoldingView = 'strength' | 'pullback' | 'flow'
type SortDir = 'asc' | 'desc'
type HoldingSortKey =
  | 'default'
  | 'symbol'
  | 'weight'
  | 'rel_1w'
  | 'rel_1m'
  | 'rel_vs_sector_1m'
  | 'trend'
  | 'rvol_1d'
  | 'resilience_status'
  | 'd_atr'
  | 's50'
  | 'rr'
  | 'ema20'
  | 'sma50'
  | 'market_cap'
  | 'adv20'
  | 'adr20_pct'
  | 'large_net'
  | 'large_net_pct_dv'

const PERIOD_OPTIONS = [
  { value: 'day', label: '日线' },
  { value: 'week', label: '周线' },
] as const

const VIEW_OPTIONS = [
  { value: 'strength', label: '默认强弱' },
  { value: 'pullback', label: '回调选股' },
  { value: 'flow', label: '资金与体量' },
] as const

const TREND_ORDER: Record<string, number> = { 上升: 3, 震荡: 2, 下降: 1 }

const DEFAULT_STATUS_BADGE = {
  label: '—',
  className: 'bg-transparent text-muted-foreground border-transparent',
  rank: 0,
}

const STATUS_BADGE: Record<string, { label: string; className: string; rank: number }> = {
  held_plus: { label: 'Held+', className: 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300', rank: 4 },
  held: { label: 'Held', className: 'border-sky-500/28 bg-sky-500/14 text-sky-300', rank: 3 },
  normal: { label: '正常', className: 'border-border bg-elevated text-slate-300', rank: 2 },
  broke_after_trough: { label: '补跌', className: 'border-rose-500/28 bg-rose-500/14 text-rose-300', rank: 1 },
  inactive: DEFAULT_STATUS_BADGE,
}

const MA_STATE_RANK: Record<string, number> = { never_broke: 3, reclaimed: 2, below: 1 }

function compactUsd(value: number | null | undefined): string {
  if (value == null) return '—'
  const abs = Math.abs(value)
  if (abs >= 1e12) return `$${(value / 1e12).toFixed(2)}T`
  if (abs >= 1e9) return `$${(value / 1e9).toFixed(abs >= 100e9 ? 0 : 1)}B`
  if (abs >= 1e6) return `$${(value / 1e6).toFixed(abs >= 100e6 ? 0 : 1)}M`
  return `$${Math.round(value).toLocaleString('en-US')}`
}

function signedFixed(value: number | null | undefined, digits = 2, suffix = ''): string {
  if (value == null) return '—'
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}${suffix}`
}

function formatMaState(state: string | null | undefined, reclaimDate: string | null | undefined): {
  text: string
  className: string
} {
  if (state === 'never_broke') return { text: '未破', className: 'text-pos' }
  if (state === 'reclaimed') {
    const short = reclaimDate && reclaimDate.length >= 10 ? reclaimDate.slice(5, 10) : null
    return { text: short ? `收复 ${short}` : '收复', className: 'text-info' }
  }
  if (state === 'below') return { text: '线下', className: 'text-muted-foreground' }
  return { text: '—', className: 'text-muted-foreground' }
}

/** Deterministic resilience-v1 phase-aware tuple comparison (lower tuple = stronger candidate). */
function resilienceRankTuple(h: HoldingRow, phase: string | undefined): [number, number, number, string] {
  if (!h.us_listed) return [9, Infinity, Infinity, h.symbol]
  const negD = h.d_atr != null ? -h.d_atr : Infinity
  const negS = h.s50 != null ? -h.s50 : Infinity
  const negRr = h.rr != null ? -h.rr : Infinity
  if (phase === 'rebound') {
    if (h.resilience_status === 'held_plus') return [0, negD, negS, h.symbol]
    if (h.resilience_status === 'held') return [1, negD, negS, h.symbol]
    if (h.resilience_status === 'normal' && h.rr != null) return [2, negRr, negD, h.symbol]
    if (h.resilience_status === 'normal' && h.d_atr != null) return [3, negD, negS, h.symbol]
    if (h.resilience_status === 'broke_after_trough') return [4, negD, negS, h.symbol]
    return [5, negD, negS, h.symbol]
  }
  if (h.resilience_status === 'held_plus') return [0, negD, negS, h.symbol]
  if (h.resilience_status === 'held') return [1, negD, negS, h.symbol]
  if (h.resilience_status === 'normal' && h.d_atr != null) return [2, negD, negS, h.symbol]
  if (h.resilience_status === 'broke_after_trough') return [3, negD, negS, h.symbol]
  return [4, negD, negS, h.symbol]
}

function compareTuples(a: [number, number, number, string], b: [number, number, number, string]): number {
  if (a[0] !== b[0]) return a[0] < b[0] ? -1 : 1
  if (a[1] !== b[1]) return a[1] < b[1] ? -1 : 1
  if (a[2] !== b[2]) return a[2] < b[2] ? -1 : 1
  if (a[3] !== b[3]) return a[3] < b[3] ? -1 : 1
  return 0
}

function numericValue(h: HoldingRow, key: HoldingSortKey): number | null {
  if (key === 'weight') return h.weight
  if (!h.us_listed) return null
  switch (key) {
    case 'rel_1w':
      return h.rel_1w ?? null
    case 'rel_1m':
      return h.rel_1m ?? null
    case 'rel_vs_sector_1m':
      return h.rel_vs_sector_1m ?? null
    case 'trend':
      return h.trend ? (TREND_ORDER[h.trend] ?? null) : null
    case 'rvol_1d':
      return h.rvol_1d ?? null
    case 'resilience_status':
      return STATUS_BADGE[h.resilience_status]?.rank ?? 0
    case 'd_atr':
      return h.d_atr ?? null
    case 's50':
      return h.s50 ?? null
    case 'rr':
      return h.rr ?? null
    case 'ema20':
      return h.ema20_state ? (MA_STATE_RANK[h.ema20_state] ?? null) : null
    case 'sma50':
      return h.sma50_state ? (MA_STATE_RANK[h.sma50_state] ?? null) : null
    case 'market_cap':
      return h.market_cap ?? null
    case 'adv20':
      return h.adv20 ?? null
    case 'adr20_pct':
      return h.adr20_pct ?? null
    case 'large_net':
      return h.large_net ?? null
    case 'large_net_pct_dv':
      return h.large_net_pct_dv ?? null
    default:
      return null
  }
}

export function SectorDrawer({
  symbol,
  period,
  onPeriodChange,
  variant = 'docked',
  onClose,
}: {
  symbol: string
  period: Period
  onPeriodChange: (next: Period) => void
  variant?: 'docked' | 'overlay'
  onClose: () => void
}) {
  const query = useQuery(sectorQuery(symbol, period))
  const { openQuickFact } = useQuickFact()

  const candleSeries = useMemo<ChartSeriesConfig[]>(() => {
    const d = query.data
    if (!d) return []
    return [
      {
        id: 'candles',
        label: d.symbol,
        kind: 'candlestick',
        data: [],
        candles: d.candles,
        formatValue: (v) => v.toFixed(2),
      },
      {
        id: 'ma-short',
        label: d.ma_labels[0] ?? 'MA 短',
        kind: 'line',
        color: CHART_COLORS.warn,
        lineWidth: 1,
        data: d.ma_short,
        formatValue: (v) => v.toFixed(2),
      },
      {
        id: 'ma-long',
        label: d.ma_labels[1] ?? 'MA 长',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 1,
        data: d.ma_long,
        formatValue: (v) => v.toFixed(2),
      },
      {
        id: 'volume',
        label: '成交量',
        kind: 'histogram',
        color: 'rgba(148, 163, 184, 0.28)',
        priceScaleId: 'volume',
        data: d.volume,
        hideInLegend: true,
      },
      {
        id: 'volume-ma20',
        label: '20期均量',
        kind: 'line',
        color: CHART_COLORS.benchB,
        lineWidth: 1,
        priceScaleId: 'volume',
        data: d.volume_ma20,
        hideInLegend: true,
      },
    ]
  }, [query.data])

  const ratioSeries = useMemo<ChartSeriesConfig[]>(() => {
    const d = query.data
    if (!d) return []
    return [
      {
        id: 'ratio',
        label: `${symbol} ÷ SPY`,
        kind: 'line',
        color: CHART_COLORS.info,
        data: d.ratio,
        formatValue: (v) => v.toFixed(3),
      },
    ]
  }, [query.data, symbol])

  return (
    <Inspector
      ariaLabel={`${symbol} 详情`}
      title={symbol}
      subtitle={query.data?.label}
      variant={variant}
      onClose={onClose}
      actions={
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => openQuickFact(symbol)}
            title={`打开 ${symbol} 标的速览`}
            className="inline-flex h-6 items-center gap-0.5 rounded border border-border-strong bg-inset px-1.5 text-[11px] text-info transition-colors hover:bg-hover"
          >
            <span>速览</span>
            <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
          </button>
          <Segmented ariaLabel="K线周期" value={period} options={PERIOD_OPTIONS} onChange={onPeriodChange} size="xs" />
        </div>
      }
      className={variant === 'docked' ? 'max-h-[calc(100vh-112px)]' : undefined}
    >
      {query.isPending && <p className="py-4 text-xs text-muted-foreground">正在读取…</p>}
      {query.isError && <p className="py-4 text-xs text-rose-300">{query.error.message}</p>}
      {query.data && (
        <div className="flex flex-col gap-3">
          <div>
            <LightweightChartWrapper
              series={candleSeries}
              height={232}
              scaleMargins={{ top: 0.05, bottom: 0.3 }}
              priceScaleMargins={{ volume: { top: 0.75, bottom: 0 } }}
              visibleLogicalTail={period === 'week' ? 160 : 260}
              testId="sector-chart"
            />
            <p className="mt-1 text-xs text-muted tabular-nums">
              <span className="text-amber-400">● {query.data.ma_labels[0]}</span>
              <span className="ml-2.5 text-sky-400">● {query.data.ma_labels[1]}</span>
              <span className="ml-2.5">灰柱为成交量，灰线为 20 期均量 · 截至 {query.data.as_of ?? '—'}</span>
            </p>
          </div>
          <div>
            <LightweightChartWrapper
              series={ratioSeries}
              height={88}
              paneTitle="相对 SPY 的比值"
              interactive={false}
              testId="line-chart"
            />
          </div>
          <Holdings key={query.data.symbol} data={query.data} />
        </div>
      )}
    </Inspector>
  )
}

function Holdings({ data }: { data: SectorDetail }) {
  const { openQuickFact } = useQuickFact()
  const [view, setView] = useState<HoldingView>('strength')
  const [hideSpec, setHideSpec] = useState(false)
  const [sortState, setSortState] = useState<{ key: HoldingSortKey; dir: SortDir }>({
    key: 'default',
    dir: 'desc',
  })

  const pw = data.pullback_window
  const phase = pw?.phase
  const specCountInRows = useMemo(
    () => data.holdings.filter((h) => h.tier === 'speculative').length,
    [data.holdings],
  )

  const handleViewChange = (next: HoldingView) => {
    setView(next)
    setSortState({ key: 'default', dir: 'desc' })
  }

  const toggleSort = (key: HoldingSortKey) => {
    setSortState((prev) => {
      if (prev.key === key) {
        return { key, dir: prev.dir === 'desc' ? 'asc' : 'desc' }
      }
      return { key, dir: key === 'symbol' ? 'asc' : 'desc' }
    })
  }

  const sortedRows = useMemo(() => {
    const filtered = hideSpec ? data.holdings.filter((h) => h.tier !== 'speculative') : [...data.holdings]
    if (sortState.key === 'default') {
      if (view === 'pullback') {
        return [...filtered].sort((a, b) => compareTuples(resilienceRankTuple(a, phase), resilienceRankTuple(b, phase)))
      }
      return filtered
    }
    if (sortState.key === 'symbol') {
      const sign = sortState.dir === 'asc' ? 1 : -1
      return [...filtered].sort((a, b) => sign * a.symbol.localeCompare(b.symbol))
    }
    const sign = sortState.dir === 'desc' ? -1 : 1
    return [...filtered].sort((a, b) => {
      const av = numericValue(a, sortState.key)
      const bv = numericValue(b, sortState.key)
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      if (av !== bv) return sign * (av - bv)
      return a.symbol.localeCompare(b.symbol)
    })
  }, [data.holdings, hideSpec, phase, sortState.dir, sortState.key, view])

  const modeTitle =
    data.holdings_mode === 'custom_basket'
      ? `自定义篮子成分（${data.holdings.length} 只${data.weighting_mode === 'capped_cw' ? ' · Capped-CW' : ' · 等权回退'}）`
      : data.holdings_mode === 'curated_proxy'
        ? `标普 500 代理成分（${data.holdings.length} 只）`
        : `前 ${data.holdings.length} 大持仓`

  const pullbackLabel = pw?.active
    ? pw.phase === 'rebound'
      ? `反弹期 ${percent(pw.spx_drawdown_pct)}/${percent(pw.spx_rebound_pct)}`
      : `下跌期 ${percent(pw.spx_drawdown_pct)}`
    : '无回调窗口'

  const colCount = 7

  return (
    <section aria-label="成分股明细" className="flex flex-col gap-1.5">
      <div
        aria-label="成分摘要"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-border bg-inset px-2 py-1 text-[11px] text-muted-foreground tabular-nums"
      >
        <span>
          机构龙头 <strong className="font-mono font-medium text-foreground">{data.leader_count ?? '—'}</strong> 只
        </span>
        <span aria-hidden="true">·</span>
        <span>
          情绪股 <strong className="font-mono font-medium text-foreground">{data.spec_count ?? '—'}</strong> 只
        </span>
        <span aria-hidden="true">·</span>
        <span>
          站上 EMA20{' '}
          <strong className="font-mono font-medium text-foreground">
            {data.breadth_ema20_pct != null ? `${Math.round(data.breadth_ema20_pct)}%` : '—'}
          </strong>
        </span>
        <span aria-hidden="true">·</span>
        <span
          className={cn(
            pw?.active ? (pw.phase === 'rebound' ? 'font-medium text-info' : 'font-medium text-warn') : '',
          )}
        >
          {pullbackLabel}
        </span>
        {data.is_local_hype && (
          <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[10px] font-medium text-amber-300">
            🔥局部情绪
          </span>
        )}
        {data.holdings_mode === 'curated_proxy' && (
          <span className="rounded border border-border bg-elevated px-1 py-0 text-[10px] text-slate-300">
            代理成分
          </span>
        )}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <h3 className="text-[11px] font-medium text-muted-foreground">
          {modeTitle}
          {data.holdings_as_of ? ` · 快照 ${data.holdings_as_of}` : ''}
          {data.flow_coverage ? ` · 大单覆盖 ${data.flow_coverage}` : ''}
        </h3>
        {data.holdings.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            <Segmented ariaLabel="成分视图" value={view} options={VIEW_OPTIONS} onChange={handleViewChange} size="xs" />
            <button
              type="button"
              aria-pressed={hideSpec}
              onClick={() => setHideSpec((prev) => !prev)}
              className={cn(
                'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] transition-colors whitespace-nowrap',
                hideSpec
                  ? 'border-amber-500/35 bg-amber-500/14 font-medium text-amber-300'
                  : 'border-border bg-inset text-muted-foreground hover:text-foreground',
              )}
            >
              <span>隐藏 🔥 情绪股</span>
              {specCountInRows > 0 && <span className="text-[10px] tabular-nums">({specCountInRows})</span>}
            </button>
          </div>
        )}
      </div>

      {data.holdings.length > 0 && (data.holdings_note ?? data.purity_note) && (
        <p className="text-[11px] leading-snug text-muted-foreground">{data.holdings_note ?? data.purity_note}</p>
      )}
      {data.tier_benchmark_status !== 'ok' && data.tier_benchmark_warning && (
        <p className="text-[11px] leading-snug text-amber-300">{data.tier_benchmark_warning}</p>
      )}

      {data.holdings.length === 0 ? (
        <p className="mt-1 text-xs text-muted-foreground">{data.holdings_note ?? '暂无持仓数据（每周更新一次）'}</p>
      ) : sortedRows.length === 0 ? (
        <p className="mt-1 text-xs text-muted-foreground">当前已隐藏全部情绪股，取消勾选可恢复显示。</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead className="bg-inset text-[11px] text-muted-foreground">
              <tr className="border-b border-border">
                <th className="py-1 text-left font-normal">
                  <SortHeader
                    label="代码"
                    align="left"
                    active={sortState.key === 'symbol'}
                    direction={sortState.dir}
                    onClick={() => toggleSort('symbol')}
                  />
                </th>
                {view === 'strength' && (
                  <>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="权重"
                        active={sortState.key === 'weight'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('weight')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="1周"
                        active={sortState.key === 'rel_1w'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('rel_1w')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="1月"
                        active={sortState.key === 'rel_1m'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('rel_1m')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="相对板块"
                        active={sortState.key === 'rel_vs_sector_1m'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('rel_vs_sector_1m')}
                      />
                    </th>
                    <th className="py-1 pl-1.5 text-left font-normal">
                      <SortHeader
                        label="趋势"
                        align="left"
                        active={sortState.key === 'trend'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('trend')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="量比"
                        active={sortState.key === 'rvol_1d'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('rvol_1d')}
                      />
                    </th>
                  </>
                )}
                {view === 'pullback' && (
                  <>
                    <th className="px-1 py-1 text-left font-normal">
                      <SortHeader
                        label="状态"
                        align="left"
                        active={sortState.key === 'resilience_status'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('resilience_status')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="d_atr"
                        active={sortState.key === 'd_atr'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('d_atr')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="s50"
                        active={sortState.key === 's50'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('s50')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="RR"
                        active={sortState.key === 'rr'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('rr')}
                      />
                    </th>
                    <th className="px-1 py-1 text-left font-normal">
                      <SortHeader
                        label="EMA20"
                        align="left"
                        active={sortState.key === 'ema20'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('ema20')}
                      />
                    </th>
                    <th className="px-1 py-1 text-left font-normal">
                      <SortHeader
                        label="SMA50"
                        align="left"
                        active={sortState.key === 'sma50'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('sma50')}
                      />
                    </th>
                  </>
                )}
                {view === 'flow' && (
                  <>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="权重"
                        active={sortState.key === 'weight'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('weight')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="市值"
                        active={sortState.key === 'market_cap'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('market_cap')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="ADV20"
                        active={sortState.key === 'adv20'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('adv20')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="ADR20%"
                        active={sortState.key === 'adr20_pct'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('adr20_pct')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="大单净额"
                        active={sortState.key === 'large_net'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('large_net')}
                      />
                    </th>
                    <th className="px-1 py-1 text-right font-normal">
                      <SortHeader
                        label="大单占比"
                        active={sortState.key === 'large_net_pct_dv'}
                        direction={sortState.dir}
                        onClick={() => toggleSort('large_net_pct_dv')}
                      />
                    </th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {sortedRows.map((h) => {
                const flags = h.flags ?? []
                const lowConf = h.confidence === 'low' && flags.includes('data_lag_or_unknown')
                const hasEventGap = h.event_gap_flag || flags.includes('event_gap')
                const reitCaveat = flags.includes('reit_ni_caveat')
                const statusInfo = STATUS_BADGE[h.resilience_status] ?? DEFAULT_STATUS_BADGE
                const emaInfo = formatMaState(h.ema20_state, h.reclaim_ema20_date)
                const smaInfo = formatMaState(h.sma50_state, h.reclaim_sma50_date)
                return (
                  <tr key={h.symbol} className="group border-b border-border last:border-0 hover:bg-hover/60">
                    <td className="py-1 pr-1">
                      <div className="flex items-center gap-1 whitespace-nowrap">
                        {h.us_listed ? (
                          <button
                            type="button"
                            onClick={() => openQuickFact(h.symbol)}
                            title={`打开 ${h.symbol} 标的速览`}
                            className="text-left underline-offset-2 hover:underline"
                          >
                            <span className="font-mono font-medium text-foreground hover:text-info">{h.symbol}</span>
                          </button>
                        ) : (
                          <span className="font-mono font-medium text-foreground">{h.symbol}</span>
                        )}
                        {h.tier === 'leader' && (
                          <span className="rounded border border-emerald-500/25 bg-emerald-500/12 px-1 py-0 text-[10px] font-medium text-emerald-300">
                            龙头
                          </span>
                        )}
                        {h.tier === 'core_mid' && (
                          <span className="rounded border border-border bg-elevated px-1 py-0 text-[10px] text-slate-300">
                            中坚
                          </span>
                        )}
                        {h.tier === 'speculative' && (
                          <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[10px] font-medium text-amber-300">
                            🔥情绪
                          </span>
                        )}
                        {h.is_theme_anchor && (
                          <span
                            title="赛道流动性中军（按市值与 20 日均成交额综合排序前 1–2）"
                            className="rounded border border-sky-500/28 bg-sky-500/14 px-1 py-0 text-[10px] font-medium text-sky-300"
                          >
                            中军
                          </span>
                        )}
                        {h.scale && (
                          <span
                            title={`规模档位 ${h.scale}${h.market_cap != null ? ` · 20日均市值 ${compactUsd(h.market_cap)}` : ''}`}
                            className="text-[10px] text-slate-400"
                          >
                            {h.scale}
                          </span>
                        )}
                        {hasEventGap && (
                          <span
                            aria-label="事件跳空标记"
                            title="回调窗口内存在财报日或单日跳空 ≥15%，请区分事件跳空与趋势承接"
                            className="text-[11px] text-warn"
                          >
                            ⚠
                          </span>
                        )}
                        {lowConf && (
                          <span
                            aria-label="低置信度标记"
                            title="缺 SEC 10-K/10-Q 点时财报，已按市场指标低置信度兜底（data_lag_or_unknown）"
                            className="rounded border border-dashed border-border-strong px-0.5 text-[9px] text-slate-400"
                          >
                            低置信
                          </span>
                        )}
                        {reitCaveat && (
                          <span
                            title="REIT（SIC 6798）按净利润口径评估，未用 FFO，请人工复核"
                            className="text-[9px] text-slate-400"
                          >
                            REIT
                          </span>
                        )}
                        {h.us_listed && (
                          <span className="ml-auto inline-flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                            <Link
                              to={`/valuation?symbols=${encodeURIComponent(h.symbol)}&symbol=${encodeURIComponent(h.symbol)}`}
                              className="rounded border border-border bg-elevated px-1 py-0 text-[10px] text-info hover:underline"
                            >
                              估值 →
                            </Link>
                          </span>
                        )}
                      </div>
                    </td>
                    {view === 'strength' && (
                      <>
                        <td className="px-1 py-1 text-right font-mono">{h.weight.toFixed(1)}%</td>
                        {h.us_listed ? (
                          <>
                            <td className="px-1 py-1 text-right font-mono" style={strength(h.rel_1w)}>
                              {percent(h.rel_1w)}
                            </td>
                            <td className="px-1 py-1 text-right font-mono" style={strength(h.rel_1m)}>
                              {percent(h.rel_1m)}
                            </td>
                            <td className="px-1 py-1 text-right font-mono" style={strength(h.rel_vs_sector_1m)}>
                              {percent(h.rel_vs_sector_1m)}
                            </td>
                            <td className={cn('whitespace-nowrap py-1 pl-1.5', h.trend ? TREND_STYLE[h.trend] : undefined)}>
                              {h.trend ?? '—'}
                            </td>
                            <td className="px-1 py-1 text-right font-mono">{ratio(h.rvol_1d)}</td>
                          </>
                        ) : (
                          <td colSpan={colCount - 2} className="py-1 pl-2 text-[11px] text-muted-foreground">
                            非美股，不计算
                          </td>
                        )}
                      </>
                    )}
                    {view === 'pullback' &&
                      (h.us_listed ? (
                        <>
                          <td className="px-1 py-1 whitespace-nowrap">
                            <span className={cn('rounded border px-1 py-0 text-[10px] font-medium', statusInfo.className)}>
                              {statusInfo.label}
                            </span>
                          </td>
                          <td className={cn('px-1 py-1 text-right font-mono', h.d_atr != null && h.d_atr >= 0 ? 'text-pos' : '')}>
                            {signedFixed(h.d_atr, 2)}
                          </td>
                          <td className={cn('px-1 py-1 text-right font-mono', h.s50 != null && h.s50 >= 0 ? 'text-pos' : 'text-muted-foreground')}>
                            {signedFixed(h.s50, 2)}
                          </td>
                          <td
                            className={cn(
                              'px-1 py-1 text-right font-mono',
                              h.rr != null && h.rr >= 1.5 ? 'font-medium text-pos' : '',
                            )}
                          >
                            {h.rr != null ? `${h.rr.toFixed(2)}×` : '—'}
                          </td>
                          <td className={cn('px-1 py-1 whitespace-nowrap text-[11px]', emaInfo.className)}>
                            {emaInfo.text}
                          </td>
                          <td className={cn('px-1 py-1 whitespace-nowrap text-[11px]', smaInfo.className)}>
                            {smaInfo.text}
                          </td>
                        </>
                      ) : (
                        <td colSpan={colCount - 1} className="py-1 pl-2 text-[11px] text-muted-foreground">
                          非美股，不计算
                        </td>
                      ))}
                    {view === 'flow' && (
                      <>
                        <td className="px-1 py-1 text-right font-mono">{h.weight.toFixed(1)}%</td>
                        {h.us_listed ? (
                          <>
                            <td className="px-1 py-1 text-right font-mono">{compactUsd(h.market_cap)}</td>
                            <td className="px-1 py-1 text-right font-mono">{compactUsd(h.adv20)}</td>
                            <td className="px-1 py-1 text-right font-mono">
                              {h.adr20_pct != null ? `${h.adr20_pct.toFixed(1)}%` : '—'}
                            </td>
                            <td className="px-1 py-1 text-right font-mono">{money(h.large_net)}</td>
                            <td
                              className={cn(
                                'px-1 py-1 text-right font-mono',
                                h.large_net_pct_dv != null
                                  ? h.large_net_pct_dv > 0
                                    ? 'text-pos'
                                    : h.large_net_pct_dv < 0
                                      ? 'text-neg'
                                      : ''
                                  : 'text-muted-foreground',
                              )}
                            >
                              {percent(h.large_net_pct_dv)}
                            </td>
                          </>
                        ) : (
                          <td colSpan={colCount - 2} className="py-1 pl-2 text-[11px] text-muted-foreground">
                            非美股，不计算
                          </td>
                        )}
                      </>
                    )}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
