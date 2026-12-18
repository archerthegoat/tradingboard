import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import { type Period, type SectorDetail, type SectorRow, type SectorStretch, sectorQuery } from '@/api/queries'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { Inspector, Segmented, SortHeader, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { percent, ratio } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtFixed } from '@/pages/market/marketFormat'
import { ToggleChip } from '@/pages/market/marketUi'
import { describeFlowSource, FLOW_REGIME_META, resolveFlowRegime } from './sectorDisplay'
import { strength, TREND_STYLE } from './sectorStyles'

type HoldingRow = SectorDetail['holdings'][number]
type HoldingView = 'strength' | 'pullback'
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

const TREND_ORDER: Record<string, number> = { 上升: 3, 震荡: 2, 下降: 1 }
const MA_RANK: Record<string, number> = { never_broke: 3, reclaimed: 2, below: 1 }
const STATUS_META: Record<string, { label: string; tone: StatusBadgeTone; rank: number }> = {
  held_plus: { label: '强势坚守', tone: 'pos', rank: 4 },
  held: { label: '坚守', tone: 'info', rank: 3 },
  normal: { label: '正常', tone: 'neutral', rank: 2 },
  broke_after_trough: { label: '补跌', tone: 'neg', rank: 1 },
  inactive: { label: '—', tone: 'neutral', rank: 0 },
}

const STRENGTH_HEADERS: readonly { key: HoldingSortKey; label: string; align?: 'left' | 'right' }[] = [
  { key: 'weight', label: '权重' },
  { key: 'rel_1w', label: '1周' },
  { key: 'rel_1m', label: '1月' },
  { key: 'rel_vs_sector_1m', label: '相对板块' },
  { key: 'trend', label: '趋势', align: 'left' },
  { key: 'rvol_1d', label: '量比' },
]
const PULLBACK_HEADERS: readonly { key: HoldingSortKey; label: string; align?: 'left' | 'right' }[] = [
  { key: 'resilience_status', label: '抗跌状态', align: 'left' },
  { key: 'd_atr', label: '距高点(ATR)' },
  { key: 's50', label: '50日线位置' },
  { key: 'rr', label: '反弹比' },
  { key: 'ema20', label: 'EMA20', align: 'left' },
  { key: 'sma50', label: 'SMA50', align: 'left' },
]

function fmtMa(state: string | null | undefined, date: string | null | undefined): { text: string; cls: string } {
  if (state === 'never_broke') return { text: '未破', cls: 'text-pos' }
  if (state === 'reclaimed') return { text: date && date.length >= 10 ? `收复 ${date.slice(5, 10)}` : '收复', cls: 'text-info' }
  return { text: state === 'below' ? '线下' : '—', cls: 'text-muted' }
}

function resilienceTuple(h: HoldingRow, phase: string | undefined): [number, number, number, string] {
  if (!h.us_listed) return [9, Infinity, Infinity, h.symbol]
  const [nD, nS, nR] = [
    h.d_atr != null ? -h.d_atr : Infinity,
    h.s50 != null ? -h.s50 : Infinity,
    h.rr != null ? -h.rr : Infinity,
  ]
  if (h.resilience_status === 'held_plus') return [0, nD, nS, h.symbol]
  if (h.resilience_status === 'held') return [1, nD, nS, h.symbol]
  if (phase === 'rebound') {
    if (h.resilience_status === 'normal' && h.rr != null) return [2, nR, nD, h.symbol]
    if (h.resilience_status === 'normal' && h.d_atr != null) return [3, nD, nS, h.symbol]
    return [h.resilience_status === 'broke_after_trough' ? 4 : 5, nD, nS, h.symbol]
  }
  if (h.resilience_status === 'normal' && h.d_atr != null) return [2, nD, nS, h.symbol]
  return [h.resilience_status === 'broke_after_trough' ? 3 : 4, nD, nS, h.symbol]
}

function numericVal(h: HoldingRow, k: HoldingSortKey): number | null {
  if (k === 'weight') return h.weight
  if (!h.us_listed) return null
  if (k === 'trend') return h.trend ? (TREND_ORDER[h.trend] ?? null) : null
  if (k === 'resilience_status') return STATUS_META[h.resilience_status]?.rank ?? 0
  if (k === 'ema20') return h.ema20_state ? (MA_RANK[h.ema20_state] ?? null) : null
  if (k === 'sma50') return h.sma50_state ? (MA_RANK[h.sma50_state] ?? null) : null
  if (
    k === 'rel_1w' ||
    k === 'rel_1m' ||
    k === 'rel_vs_sector_1m' ||
    k === 'rvol_1d' ||
    k === 'd_atr' ||
    k === 's50' ||
    k === 'rr'
  ) {
    return h[k] ?? null
  }
  return null
}

/**
 * Aligns SectorDrawer Candle & `Sector ÷ SPY` Ratio series onto the exact same trailing
 * calendar bounds so both panes in `SyncedPaneGroup` share identical X-axes & crosshair sync.
 */
function buildAlignedDrawerPanes(d: SectorDetail, symbol: string, period: Period): SyncedGroupPane[] {
  const tail = period === 'week' ? 160 : 260
  const candles = d.candles.slice(-tail)
  const startDate = candles[0]?.time ?? null
  const endDate = candles[candles.length - 1]?.time ?? null

  const clipLine = (pts: readonly { time: string; value: number }[]) =>
    startDate && endDate ? pts.filter((p) => p.time >= startDate && p.time <= endDate) : pts.slice(-tail)

  const ratioMap = new Map(d.ratio.map((p) => [p.time, p.value]))
  const alignedRatio =
    candles.length > 0
      ? candles.map((c) => {
          const v = ratioMap.get(c.time)
          return v != null && Number.isFinite(v) ? { time: c.time, value: v } : { time: c.time }
        })
      : d.ratio.slice(-tail)

  return [
    {
      id: 'sector-candles',
      title: `${d.symbol} ${period === 'week' ? '周线' : '日线'}走势`,
      height: 228,
      testId: 'sector-chart',
      emptyMessage: '暂无 K 线历史序列',
      series: [
        { id: 'candles', label: d.symbol, kind: 'candlestick', data: [], candles, formatValue: (v) => v.toFixed(2) },
        { id: 'ma-short', label: d.ma_labels[0] ?? 'MA 短', kind: 'line', color: CHART_COLORS.warn, lineWidth: 1, data: clipLine(d.ma_short), formatValue: (v) => v.toFixed(2) },
        { id: 'ma-long', label: d.ma_labels[1] ?? 'MA 长', kind: 'line', color: CHART_COLORS.info, lineWidth: 1, data: clipLine(d.ma_long), formatValue: (v) => v.toFixed(2) },
      ],
    },
    {
      id: 'sector-ratio',
      title: `相对 SPY 比值 (${symbol} ÷ SPY)`,
      height: 112,
      testId: 'line-chart',
      emptyMessage: '暂无相对强弱比值序列',
      series: [
        {
          id: 'ratio',
          label: `${symbol} ÷ SPY`,
          kind: 'area',
          glow: true,
          color: CHART_COLORS.info,
          topColor: 'rgba(56, 189, 248, 0.20)',
          bottomColor: 'rgba(56, 189, 248, 0.01)',
          lineWidth: 2,
          data: alignedRatio,
          formatValue: (v) => v.toFixed(3),
        },
      ],
    },
  ]
}

export function SectorDrawer({
  symbol,
  period,
  onPeriodChange,
  stretch,
  rowMeta,
  variant = 'docked',
  onClose,
}: {
  symbol: string
  period: Period
  onPeriodChange: (next: Period) => void
  stretch?: SectorStretch | null
  rowMeta?: Pick<
    SectorRow,
    'weighting_mode' | 'large_net' | 'large_net_5d' | 'flow_regime' | 'flow_coverage' | 'flow_coverage_pct'
  > | null
  variant?: 'docked' | 'overlay'
  onClose: () => void
}) {
  const query = useQuery(sectorQuery(symbol, period))
  const { openQuickFact } = useQuickFact()

  const panes = useMemo<SyncedGroupPane[]>(
    () => (query.data ? buildAlignedDrawerPanes(query.data, symbol, period) : []),
    [period, query.data, symbol],
  )

  return (
    <Inspector
      ariaLabel={`${symbol} 详情`}
      title={symbol}
      subtitle={query.data?.label}
      variant={variant}
      onClose={onClose}
      actions={
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => openQuickFact(symbol)}
            title={`打开 ${symbol} 标的速览`}
            className="inline-flex h-7 items-center gap-1 rounded border border-border-strong bg-canvas px-2 text-xs text-info hover:bg-hover"
          >
            <span>速览</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <Segmented
            ariaLabel="K线周期"
            value={period}
            options={[{ value: 'day', label: '日线' }, { value: 'week', label: '周线' }]}
            onChange={onPeriodChange}
            size="xs"
          />
        </div>
      }
      className={variant === 'docked' ? 'max-h-[calc(100vh-116px)]' : undefined}
    >
      {query.isPending && <p className="py-4 text-table text-secondary">正在读取…</p>}
      {query.isError && <p className="py-4 text-table text-neg">{query.error.message}</p>}
      {query.data && (
        <div className="flex flex-col gap-4">
          <div data-testid="sector-synced-charts">
            <SyncedPaneGroup panes={panes} layout="stacked" showZones={false} />
          </div>
          <Holdings key={query.data.symbol} data={query.data} stretch={stretch} rowMeta={rowMeta} />
        </div>
      )}
    </Inspector>
  )
}

function Holdings({
  data,
  stretch,
  rowMeta,
}: {
  data: SectorDetail
  stretch?: SectorStretch | null
  rowMeta?: Pick<
    SectorRow,
    'weighting_mode' | 'large_net' | 'large_net_5d' | 'flow_regime' | 'flow_coverage' | 'flow_coverage_pct'
  > | null
}) {
  const { openQuickFact } = useQuickFact()
  const [view, setView] = useState<HoldingView>('strength')
  const [hideSpec, setHideSpec] = useState(false)
  const [sort, setSort] = useState<{ key: HoldingSortKey; dir: 'asc' | 'desc' }>({ key: 'default', dir: 'desc' })

  const pw = data.pullback_window
  const specCount = data.holdings.filter((h) => h.tier === 'speculative').length
  const ext200Pct = useMemo(() => {
    if (stretch?.ext200_pct != null && Number.isFinite(stretch.ext200_pct)) return stretch.ext200_pct
    const lastClose = data.candles[data.candles.length - 1]?.close
    const lastMaLong = data.ma_long[data.ma_long.length - 1]?.value
    if (
      data.ma_labels[1]?.includes('200') &&
      lastClose != null &&
      lastMaLong != null &&
      Number.isFinite(lastClose) &&
      Number.isFinite(lastMaLong) &&
      lastMaLong > 0
    ) {
      return ((lastClose - lastMaLong) / lastMaLong) * 100
    }
    return null
  }, [data.candles, data.ma_labels, data.ma_long, stretch?.ext200_pct])

  const flowRegimeMeta = rowMeta ? FLOW_REGIME_META[resolveFlowRegime(rowMeta)] : null
  const flowSourceBadge = rowMeta
    ? describeFlowSource({
        weighting_mode: rowMeta.weighting_mode,
        large_net: rowMeta.large_net,
        large_net_5d: rowMeta.large_net_5d,
        flow_coverage: rowMeta.flow_coverage ?? data.flow_coverage,
        flow_coverage_pct: rowMeta.flow_coverage_pct,
      })
    : null

  const toggleSort = (key: HoldingSortKey) =>
    setSort((p) => (p.key === key ? { key, dir: p.dir === 'desc' ? 'asc' : 'desc' } : { key, dir: key === 'symbol' ? 'asc' : 'desc' }))

  const sortedRows = useMemo(() => {
    const list = hideSpec ? data.holdings.filter((h) => h.tier !== 'speculative') : [...data.holdings]
    if (sort.key === 'default') {
      return view === 'pullback'
        ? list.sort((a, b) => {
            const ta = resilienceTuple(a, pw?.phase)
            const tb = resilienceTuple(b, pw?.phase)
            for (let i = 0; i < 4; i += 1) if (ta[i]! !== tb[i]!) return ta[i]! < tb[i]! ? -1 : 1
            return 0
          })
        : list
    }
    const sign = sort.dir === 'asc' ? 1 : -1
    if (sort.key === 'symbol') return list.sort((a, b) => sign * a.symbol.localeCompare(b.symbol))
    return list.sort((a, b) => {
      const [av, bv] = [numericVal(a, sort.key), numericVal(b, sort.key)]
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      return av !== bv ? sign * (av - bv) : a.symbol.localeCompare(b.symbol)
    })
  }, [data.holdings, hideSpec, pw?.phase, sort.dir, sort.key, view])

  const modeTitle =
    data.holdings_mode === 'custom_basket'
      ? `自定义篮子成分（${data.holdings.length} 只${data.weighting_mode === 'capped_cw' ? ' · Capped-CW' : ' · 等权回退'}）`
      : data.holdings_mode === 'curated_proxy'
        ? `标普 500 代理成分（${data.holdings.length} 只）`
        : `前 ${data.holdings.length} 大持仓`
  const headers = view === 'strength' ? STRENGTH_HEADERS : PULLBACK_HEADERS

  return (
    <section aria-label="成分股明细" className="flex flex-col gap-2.5">
      <div
        aria-label="成分摘要"
        className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 rounded-md border border-border bg-canvas px-3 py-2 text-xs text-secondary tabular-nums"
      >
        <span>机构龙头 <strong className="font-mono text-primary">{data.leader_count ?? '—'}</strong> 只</span>
        <span>·</span>
        <span>情绪股 <strong className="font-mono text-primary">{data.spec_count ?? '—'}</strong> 只</span>
        <span>·</span>
        <span>站上 EMA20 <strong className="font-mono text-primary">{data.breadth_ema20_pct != null ? `${Math.round(data.breadth_ema20_pct)}%` : '—'}</strong></span>
        {ext200Pct != null && (
          <StatusBadge
            tone="neutral"
            title={stretch?.ext200_pct_rank != null ? `距 200 日均线偏离 ${percent(ext200Pct)} · 历史分位 ${stretch.ext200_pct_rank.toFixed(0)}%` : `距 200 日均线偏离 ${percent(ext200Pct)}`}
          >
            <span aria-label="200D偏离">200D偏离 {percent(ext200Pct)}</span>
          </StatusBadge>
        )}
        {flowRegimeMeta && (
          <StatusBadge tone={flowRegimeMeta.tone} title={flowRegimeMeta.desc}>
            {flowRegimeMeta.badge}
          </StatusBadge>
        )}
        {flowSourceBadge && (
          <StatusBadge tone={flowSourceBadge.tone} title={flowSourceBadge.title}>
            {flowSourceBadge.label}
          </StatusBadge>
        )}
        <span>·</span>
        <span className={pw?.active ? (pw.phase === 'rebound' ? 'font-medium text-info' : 'font-medium text-warn') : undefined}>
          {pw?.active ? (pw.phase === 'rebound' ? `反弹期 ${percent(pw.spx_drawdown_pct)}/${percent(pw.spx_rebound_pct)}` : `下跌期 ${percent(pw.spx_drawdown_pct)}`) : '无回调窗口'}
        </span>
        {data.is_local_hype && <StatusBadge tone="warn">🔥局部情绪</StatusBadge>}
        {data.holdings_mode === 'curated_proxy' && <StatusBadge tone="neutral">代理成分</StatusBadge>}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <h3 className="font-medium text-secondary">{modeTitle}{data.holdings_as_of ? ` · ${data.holdings_as_of}` : ''}</h3>
        {data.holdings.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <Segmented
              ariaLabel="成分视图"
              value={view}
              options={[{ value: 'strength', label: '默认强弱' }, { value: 'pullback', label: '回调选股' }]}
              onChange={(n) => { setView(n); setSort({ key: 'default', dir: 'desc' }) }}
              size="xs"
            />
            <ToggleChip active={hideSpec} onClick={() => setHideSpec((v) => !v)} tone="warn">
              <span>隐藏 🔥 情绪股</span>{specCount > 0 && <span className="tabular-nums">({specCount})</span>}
            </ToggleChip>
          </div>
        )}
      </div>

      {data.holdings.length > 0 && (data.holdings_note ?? data.purity_note) && <p className="text-xs text-muted">{data.holdings_note ?? data.purity_note}</p>}
      {data.tier_benchmark_status !== 'ok' && data.tier_benchmark_warning && <p className="text-xs text-warn">{data.tier_benchmark_warning}</p>}

      {data.holdings.length === 0 ? (
        <p className="text-xs text-muted">{data.holdings_note ?? '暂无持仓数据（每周更新一次）'}</p>
      ) : sortedRows.length === 0 ? (
        <p className="text-xs text-muted">当前已隐藏全部情绪股，取消勾选可恢复显示。</p>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full border-collapse text-table tabular-nums">
            <thead className="bg-surface text-xs text-secondary">
              <tr className="border-b border-border">
                <th className="h-9 px-2.5 text-left font-medium"><SortHeader label="代码" align="left" active={sort.key === 'symbol'} direction={sort.dir} onClick={() => toggleSort('symbol')} /></th>
                {headers.map((h) => (
                  <th key={h.key} className={cn('h-9 px-2 font-medium last:px-2.5', h.align === 'left' ? 'text-left' : 'text-right')}>
                    <SortHeader label={h.label} align={h.align ?? 'right'} active={sort.key === h.key} direction={sort.dir} onClick={() => toggleSort(h.key)} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sortedRows.map((h) => {
                const flags = h.flags ?? []
                const lowConf = h.confidence === 'low' && flags.includes('data_lag_or_unknown')
                const stInfo = STATUS_META[h.resilience_status] ?? STATUS_META.inactive!
                const ema = fmtMa(h.ema20_state, h.reclaim_ema20_date)
                const sma = fmtMa(h.sma50_state, h.reclaim_sma50_date)
                const tier =
                  h.tier === 'leader'
                    ? { l: '龙头', t: 'pos' as const }
                    : h.tier === 'core_mid'
                      ? { l: '中坚', t: 'neutral' as const }
                      : h.tier === 'speculative'
                        ? { l: '🔥情绪', t: 'warn' as const }
                        : null
                return (
                  <tr key={h.symbol} className="group h-10 border-b border-border last:border-b-0 hover:bg-hover/60">
                    <td className="px-2.5 py-2 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        {h.us_listed ? (
                          <button type="button" onClick={() => openQuickFact(h.symbol)} title={`打开 ${h.symbol} 标的速览`} className="text-left hover:underline">
                            <span className="font-mono font-medium text-primary hover:text-info">{h.symbol}</span>
                          </button>
                        ) : <span className="font-mono font-medium text-primary">{h.symbol}</span>}
                        {tier && <StatusBadge tone={tier.t}>{tier.l}</StatusBadge>}
                        {h.is_theme_anchor ? (
                          <StatusBadge tone="info" title="赛道流动性中军">中军</StatusBadge>
                        ) : h.event_gap_flag || flags.includes('event_gap') ? (
                          <span aria-label="事件跳空标记" title="回调窗口内存在财报日或单日跳空 ≥15%" className="text-xs text-warn">⚠</span>
                        ) : lowConf ? (
                          <StatusBadge tone="stale" title="缺 SEC 点时财报，已按市场指标兜底">
                            <span aria-label="低置信度标记">低置信</span>
                          </StatusBadge>
                        ) : null}
                        {h.us_listed && (
                          <button
                            type="button"
                            onClick={() => openQuickFact(h.symbol)}
                            className="ml-auto text-xs text-info opacity-0 transition-opacity hover:underline group-hover:opacity-100 group-focus-within:opacity-100"
                          >
                            速览 →
                          </button>
                        )}
                      </div>
                    </td>
                    {view === 'strength' ? (
                      <>
                        <td className="px-2 py-2 text-right font-mono">{h.weight.toFixed(1)}%</td>
                        {h.us_listed ? (
                          <>
                            <td className="px-2 py-2 text-right font-mono" style={strength(h.rel_1w)}>{percent(h.rel_1w)}</td>
                            <td className="px-2 py-2 text-right font-mono" style={strength(h.rel_1m)}>{percent(h.rel_1m)}</td>
                            <td className="px-2 py-2 text-right font-mono" style={strength(h.rel_vs_sector_1m)}>{percent(h.rel_vs_sector_1m)}</td>
                            <td className={cn('px-2 py-2 whitespace-nowrap', h.trend && TREND_STYLE[h.trend])}>{h.trend ?? '—'}</td>
                            <td className="px-2.5 py-2 text-right font-mono">{ratio(h.rvol_1d)}</td>
                          </>
                        ) : <td colSpan={5} className="px-2 py-2 text-xs text-muted">非美股，不计算</td>}
                      </>
                    ) : h.us_listed ? (
                      <>
                        <td className="px-2 py-2 whitespace-nowrap"><StatusBadge tone={stInfo.tone}>{stInfo.label}</StatusBadge></td>
                        <td className={cn('px-2 py-2 text-right font-mono', h.d_atr != null && h.d_atr >= 0 && 'text-pos')}>{fmtFixed(h.d_atr, 2, true)}</td>
                        <td className={cn('px-2 py-2 text-right font-mono', h.s50 != null && h.s50 >= 0 ? 'text-pos' : 'text-muted')}>{fmtFixed(h.s50, 2, true)}</td>
                        <td className={cn('px-2 py-2 text-right font-mono', h.rr != null && h.rr >= 1.5 && 'font-medium text-pos')}>{h.rr != null ? `${h.rr.toFixed(2)}×` : '—'}</td>
                        <td className={cn('px-2 py-2 text-xs whitespace-nowrap', ema.cls)}>{ema.text}</td>
                        <td className={cn('px-2.5 py-2 text-xs whitespace-nowrap', sma.cls)}>{sma.text}</td>
                      </>
                    ) : <td colSpan={6} className="px-2 py-2 text-xs text-muted">非美股，不计算</td>}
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
