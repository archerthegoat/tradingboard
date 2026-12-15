import { useQuery } from '@tanstack/react-query'
import { Activity, ArrowUpRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type CrossAssetClassKey,
  type CrossAssetRowModel,
  type CrossAssetVolRegime,
  macroChartsQuery,
  macroVolDrilldownQuery,
} from '@/api/macroQueries'
import {
  type ChartPoint,
  type ChartPriceLine,
  type ChartSeriesConfig,
  LightweightChartWrapper,
} from '@/components/charts/LightweightChartWrapper'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { MethodNote, Segmented, SortHeader } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { VOL_REGIME_META } from '@/pages/quant/v4QuantFormat'

type AssetClassFilter = 'all' | CrossAssetClassKey
type ScoreboardSortKey =
  | 'ret_1w'
  | 'ret_1m'
  | 'ret_3m'
  | 'ret_1y'
  | 'tsmom_126'
  | 'ann_vol'
  | 'ewma_vol'
  | 'garch_vol'
  | 'max_dd_1y'
  | 'vol_regime'
type DrilldownWindow = '126' | '252' | '504'

const ASSET_CLASS_PILLS: readonly { value: AssetClassFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'us_broad', label: '美股宽基' },
  { value: 'us_sector', label: '美股板块' },
  { value: 'rates', label: '美债利率' },
  { value: 'credit', label: '信用利差' },
  { value: 'precious_metals', label: '黄金贵金属' },
  { value: 'commodities_fx', label: '大宗与外汇' },
  { value: 'international', label: '国际权益' },
]

const ASSET_CLASS_LABEL: Record<CrossAssetClassKey, string> = {
  us_broad: '美股宽基',
  us_sector: '美股板块',
  rates: '美债利率',
  credit: '信用利差',
  precious_metals: '黄金贵金属',
  commodities_fx: '大宗与外汇',
  international: '国际权益',
}

const REGIME_SORT_RANK: Record<CrossAssetVolRegime, number> = {
  crisis: 4,
  high_vol: 3,
  normal_vol: 2,
  low_vol: 1,
  unknown: 0,
}

const DRILLDOWN_WINDOWS: readonly { value: DrilldownWindow; label: string }[] = [
  { value: '126', label: '126d' },
  { value: '252', label: '252d' },
  { value: '504', label: '504d' },
]

function fmtVolPct(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return `${val.toFixed(1)}%`
}

function fmtMaxDd(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '—'
  const signed = val > 0 ? -val : val
  return `${signed.toFixed(1)}%`
}

function zipVolPoints(dates: readonly string[], vals: readonly (number | null | undefined)[]): ChartPoint[] {
  const out: ChartPoint[] = []
  const n = Math.min(dates.length, vals.length)
  for (let i = 0; i < n; i += 1) {
    const t = dates[i]
    const v = vals[i]
    if (t && typeof v === 'number' && Number.isFinite(v)) {
      out.push({ time: t, value: v })
    }
  }
  return out
}

export function CrossAssetScoreboard() {
  const { openQuickFact } = useQuickFact()
  const macroQuery = useQuery(macroChartsQuery('5Y'))
  const [classFilter, setClassFilter] = useState<AssetClassFilter>('all')
  const [sortKey, setSortKey] = useState<ScoreboardSortKey>('ret_1m')
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc')
  const [manualSymbol, setManualSymbol] = useState<string | null>(null)
  const [volWindow, setVolWindow] = useState<DrilldownWindow>('252')

  const rows = useMemo(() => macroQuery.data?.cross_asset_36 ?? [], [macroQuery.data?.cross_asset_36])

  const countsByClass = useMemo(() => {
    const map: Record<AssetClassFilter, number> = {
      all: rows.length,
      us_broad: 0,
      us_sector: 0,
      rates: 0,
      credit: 0,
      precious_metals: 0,
      commodities_fx: 0,
      international: 0,
    }
    for (const r of rows) {
      if (r.asset_class in map) {
        map[r.asset_class] += 1
      }
    }
    return map
  }, [rows])

  const filteredSortedRows = useMemo(() => {
    const base = classFilter === 'all' ? rows : rows.filter((r) => r.asset_class === classFilter)
    const sign = sortDir === 'desc' ? -1 : 1
    return [...base].sort((a, b) => {
      const av = sortKey === 'vol_regime' ? REGIME_SORT_RANK[a.vol_regime] : a[sortKey]
      const bv = sortKey === 'vol_regime' ? REGIME_SORT_RANK[b.vol_regime] : b[sortKey]
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      if (av !== bv) return sign * (av - bv)
      return a.symbol.localeCompare(b.symbol)
    })
  }, [classFilter, rows, sortDir, sortKey])

  const activeSymbol = useMemo(() => {
    if (manualSymbol && rows.some((r) => r.symbol === manualSymbol)) return manualSymbol
    const spy = rows.find((r) => r.symbol === 'SPY')
    if (spy) return spy.symbol
    return filteredSortedRows[0]?.symbol ?? rows[0]?.symbol ?? 'SPY'
  }, [filteredSortedRows, manualSymbol, rows])

  const activeRow: CrossAssetRowModel | undefined = useMemo(
    () => rows.find((r) => r.symbol === activeSymbol),
    [activeSymbol, rows],
  )

  const drillQuery = useQuery(macroVolDrilldownQuery(activeSymbol, Number(volWindow)))

  const drillSeries = useMemo<ChartSeriesConfig[]>(() => {
    const d = drillQuery.data
    if (!d) return []
    const out: ChartSeriesConfig[] = []
    const ewmaPts = zipVolPoints(d.dates, d.ewma_vol_pct)
    const rv21Pts = zipVolPoints(d.dates, d.rv21_vol_pct)
    if (ewmaPts.length > 0) {
      out.push({
        id: 'ewma',
        label: 'EWMA',
        kind: 'line',
        color: CHART_COLORS.info,
        lineWidth: 2,
        data: ewmaPts,
        formatValue: (v) => `${v.toFixed(1)}%`,
      })
    }
    if (rv21Pts.length > 0) {
      out.push({
        id: 'rv21',
        label: '21d 实现波动',
        kind: 'line',
        color: CHART_COLORS.benchB,
        lineStyle: 'dashed',
        lineWidth: 1,
        data: rv21Pts,
        formatValue: (v) => `${v.toFixed(1)}%`,
      })
    }
    return out
  }, [drillQuery.data])

  const drillPriceLines = useMemo<ChartPriceLine[]>(() => {
    const g = drillQuery.data?.garch_latest_pct
    if (typeof g !== 'number' || !Number.isFinite(g)) return []
    return [{ price: g, color: CHART_COLORS.warn, title: `GARCH ${g.toFixed(1)}%`, lineStyle: 'dashed' }]
  }, [drillQuery.data?.garch_latest_pct])

  const drillZones = useMemo<ShadedZone[]>(() => {
    const rz = drillQuery.data?.regime_zones ?? []
    return rz
      .filter((z) => z.regime === 'crisis' || z.regime === 'high_vol' || z.regime === 'low_vol')
      .map((z) => ({
        start: z.start,
        end: z.end,
        fill:
          z.regime === 'crisis'
            ? 'rgba(244, 63, 94, 0.14)'
            : z.regime === 'high_vol'
              ? 'rgba(245, 158, 11, 0.10)'
              : 'rgba(56, 189, 248, 0.06)',
        label: z.label,
        labelColor:
          z.regime === 'crisis'
            ? 'rgba(251, 113, 133, 0.85)'
            : z.regime === 'high_vol'
              ? 'rgba(251, 191, 36, 0.80)'
              : 'rgba(56, 189, 248, 0.72)',
      }))
  }, [drillQuery.data?.regime_zones])

  const toggleSort = (nextKey: ScoreboardSortKey) => {
    if (sortKey === nextKey) {
      setSortDir((prev) => (prev === 'desc' ? 'asc' : 'desc'))
    } else {
      setSortKey(nextKey)
      setSortDir('desc')
    }
  }

  if (macroQuery.isPending) {
    return (
      <section
        aria-label="36 ETF 跨资产记分牌"
        className="rounded-lg border border-border bg-surface p-3.5 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">36 ETF × 7 类跨资产记分牌与因果波动下钻</span>
          <span>加载中…</span>
        </div>
      </section>
    )
  }

  if (macroQuery.isError || !macroQuery.data || rows.length === 0) {
    return (
      <section
        aria-label="36 ETF 跨资产记分牌"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-dashed border-border bg-surface px-3.5 py-2.5 text-xs text-muted-foreground"
      >
        <div className="flex items-center gap-2">
          <Activity className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
          <span className="font-medium text-foreground">36 ETF × 7 类跨资产记分牌</span>
          <span>
            {macroQuery.isError
              ? macroQuery.error.message
              : '宏观跨资产端点暂未就绪或无 36-ETF 序列，已降级展示下方 CBOE IV 与 PCA 面板。'}
          </span>
        </div>
        <span className="font-mono text-[10px] text-slate-400">GET /api/screens/macro-charts</span>
      </section>
    )
  }

  const activeRegimeMeta = activeRow ? VOL_REGIME_META[activeRow.vol_regime] ?? VOL_REGIME_META.unknown : null

  return (
    <section
      aria-label="36 ETF 跨资产记分牌"
      className="@container flex flex-col gap-3 rounded-lg border border-border bg-surface p-3 text-xs"
    >
      {/* Header + 7-Class Filter Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <Activity className="h-4 w-4 text-info" aria-hidden="true" />
            <span>36 ETF × 7 类跨资产动量与因果波动记分牌</span>
          </h2>
          <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
            共 {rows.length} 只 · 截至 {macroQuery.data.as_of ?? '—'}
          </span>
          <MethodNote label="记分牌口径" title="36 ETF 跨资产记分牌与 252d 因果波动下钻">
            <div className="space-y-1.5">
              <p>
                覆盖 7 大资产类别（美股宽基、美股板块、美债利率、信用利差、黄金贵金属、大宗与外汇、国际权益）；点击任意行切换上方 252 日交互式因果波动率下钻图，点击代码徽章直接打开标的速览抽屉。
              </p>
              <p>
                TSMOM(126) 为近 126 个交易日（约 6 个月）累计涨跌幅（%）；EWMA、21d 实现波动与 GARCH(1,1) 严格遵循因果递推（无未来函数）。
              </p>
            </div>
          </MethodNote>
        </div>

        <div role="group" aria-label="资产类别筛选" className="flex flex-wrap items-center gap-1">
          {ASSET_CLASS_PILLS.map((pill) => {
            const active = classFilter === pill.value
            const count = countsByClass[pill.value]
            if (pill.value !== 'all' && count === 0) return null
            return (
              <button
                key={pill.value}
                type="button"
                aria-pressed={active}
                onClick={() => setClassFilter(pill.value)}
                className={cn(
                  'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition-colors whitespace-nowrap',
                  active
                    ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                    : 'border-border bg-inset text-muted-foreground hover:border-border-strong hover:text-foreground',
                )}
              >
                <span>{pill.label}</span>
                <span className="font-mono text-[10px] tabular-nums opacity-75">{count}</span>
              </button>
            )
          })}
        </div>
      </div>

      {/* Interactive 252d Volatility Drilldown Panel */}
      <div
        role="region"
        aria-label="跨资产因果波动率下钻图"
        className="flex flex-col gap-2 rounded-md border border-border bg-inset/60 p-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 tabular-nums">
            <button
              type="button"
              onClick={() => openQuickFact(activeSymbol)}
              title={`点击打开 ${activeSymbol} 标的速览`}
              className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/14 px-2 py-0.5 font-mono text-xs font-semibold text-sky-200 transition-colors hover:bg-sky-500/24"
            >
              <span>{activeSymbol}</span>
              <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
            </button>
            {activeRow && (
              <>
                <span className="font-medium text-foreground">{activeRow.name}</span>
                <span className="rounded border border-border bg-elevated px-1.5 py-0 text-[10px] text-muted-foreground">
                  {ASSET_CLASS_LABEL[activeRow.asset_class]}
                </span>
                {activeRegimeMeta && (
                  <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', activeRegimeMeta.chip)}>
                    {activeRegimeMeta.label}
                  </span>
                )}
                <span className="font-mono text-[11px] text-slate-300">
                  EWMA {fmtVolPct(activeRow.ewma_vol)} · GARCH {fmtVolPct(activeRow.garch_vol)} · Ann{' '}
                  {fmtVolPct(activeRow.ann_vol)}
                </span>
              </>
            )}
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[10px] text-muted-foreground">点击下表任意行切换标的</span>
            <Segmented
              ariaLabel="波动下钻窗口"
              value={volWindow}
              options={DRILLDOWN_WINDOWS}
              onChange={setVolWindow}
              size="xs"
            />
          </div>
        </div>

        <LightweightChartWrapper
          series={drillSeries}
          height={240}
          priceLines={drillPriceLines}
          zones={drillZones}
          testId="cross-asset-vol-drilldown"
          emptyMessage={
            drillQuery.isPending
              ? `正在加载 ${activeSymbol} ${volWindow}日 因果波动序列…`
              : `暂无 ${activeSymbol} 因果波动下钻序列`
          }
        />
      </div>

      {/* 36-ETF Sortable Table */}
      <div className="overflow-x-auto rounded-md border border-border">
        <table className="w-full border-collapse text-[11px] tabular-nums">
          <thead className="sticky top-0 z-10 bg-inset text-[11px] text-muted-foreground">
            <tr className="border-b border-border">
              <th className="py-1.5 pl-2 pr-1.5 text-left font-normal whitespace-nowrap">标的</th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">价格</th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="1W"
                  active={sortKey === 'ret_1w'}
                  direction={sortDir}
                  onClick={() => toggleSort('ret_1w')}
                />
              </th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="1M"
                  active={sortKey === 'ret_1m'}
                  direction={sortDir}
                  onClick={() => toggleSort('ret_1m')}
                />
              </th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="3M"
                  active={sortKey === 'ret_3m'}
                  direction={sortDir}
                  onClick={() => toggleSort('ret_3m')}
                />
              </th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="1Y"
                  active={sortKey === 'ret_1y'}
                  direction={sortDir}
                  onClick={() => toggleSort('ret_1y')}
                />
              </th>
              <th
                className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap"
                title="TSMOM(126)：近 126 个交易日累计涨跌幅"
              >
                <SortHeader
                  label="TSMOM"
                  active={sortKey === 'tsmom_126'}
                  direction={sortDir}
                  onClick={() => toggleSort('tsmom_126')}
                />
              </th>
              <th
                className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap"
                title="Ann Vol：年化波动率"
              >
                <SortHeader
                  label="年化波"
                  active={sortKey === 'ann_vol'}
                  direction={sortDir}
                  onClick={() => toggleSort('ann_vol')}
                />
              </th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="EWMA"
                  active={sortKey === 'ewma_vol'}
                  direction={sortDir}
                  onClick={() => toggleSort('ewma_vol')}
                />
              </th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="GARCH"
                  active={sortKey === 'garch_vol'}
                  direction={sortDir}
                  onClick={() => toggleSort('garch_vol')}
                />
              </th>
              <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
                <SortHeader
                  label="MaxDD"
                  active={sortKey === 'max_dd_1y'}
                  direction={sortDir}
                  onClick={() => toggleSort('max_dd_1y')}
                />
              </th>
              <th
                className="py-1.5 pl-1.5 pr-2 text-right font-normal whitespace-nowrap"
                title="Vol Regime：因果波动率分期"
              >
                <SortHeader
                  label="波动分期"
                  active={sortKey === 'vol_regime'}
                  direction={sortDir}
                  onClick={() => toggleSort('vol_regime')}
                />
              </th>
            </tr>
          </thead>
          <tbody>
            {filteredSortedRows.map((row) => {
              const isSelected = row.symbol === activeSymbol
              const regimeMeta = VOL_REGIME_META[row.vol_regime] ?? VOL_REGIME_META.unknown
              return (
                <tr
                  key={row.symbol}
                  data-etf-symbol={row.symbol}
                  aria-selected={isSelected}
                  onClick={() => setManualSymbol(row.symbol)}
                  className={cn(
                    'cursor-pointer border-b border-border last:border-0 transition-colors',
                    isSelected ? 'bg-hover ring-1 ring-inset ring-sky-400/40' : 'hover:bg-hover/60',
                  )}
                >
                  <td className="py-1.5 pl-2 pr-1.5 whitespace-nowrap">
                    <div className="flex flex-col gap-0.5 @[960px]:flex-row @[960px]:items-center @[960px]:gap-1.5">
                      <div className="flex items-center gap-1 @[960px]:contents">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            openQuickFact(row.symbol)
                          }}
                          title={`打开 ${row.symbol} 标的速览`}
                          className="rounded border border-border-strong bg-inset px-1.5 py-0 font-mono text-[11px] font-semibold text-foreground transition-colors hover:border-sky-400/60 hover:text-info @[960px]:order-1"
                        >
                          {row.symbol}
                        </button>
                        <span className="rounded bg-elevated px-1 py-0 text-[9px] text-muted-foreground @[960px]:order-3">
                          {ASSET_CLASS_LABEL[row.asset_class]}
                        </span>
                      </div>
                      <span
                        className="max-w-[104px] truncate text-[10px] text-muted-foreground @[960px]:order-2 @[960px]:max-w-[130px] @[960px]:text-[11px] @[960px]:text-slate-300"
                        title={row.name}
                      >
                        {row.name}
                      </span>
                    </div>
                  </td>
                  <td className="px-1.5 py-1.5 text-right font-mono text-foreground whitespace-nowrap">
                    {price(row.price)}
                  </td>
                  <td className={cn('px-1.5 py-1.5 text-right font-mono whitespace-nowrap', changeColor(row.ret_1w))}>
                    {percent(row.ret_1w)}
                  </td>
                  <td className={cn('px-1.5 py-1.5 text-right font-mono whitespace-nowrap', changeColor(row.ret_1m))}>
                    {percent(row.ret_1m)}
                  </td>
                  <td className={cn('px-1.5 py-1.5 text-right font-mono whitespace-nowrap', changeColor(row.ret_3m))}>
                    {percent(row.ret_3m)}
                  </td>
                  <td className={cn('px-1.5 py-1.5 text-right font-mono whitespace-nowrap', changeColor(row.ret_1y))}>
                    {percent(row.ret_1y)}
                  </td>
                  <td className={cn('px-1.5 py-1.5 text-right font-mono whitespace-nowrap', changeColor(row.tsmom_126))}>
                    {percent(row.tsmom_126)}
                  </td>
                  <td className="px-1.5 py-1.5 text-right font-mono text-slate-300 whitespace-nowrap">
                    {fmtVolPct(row.ann_vol)}
                  </td>
                  <td className="px-1.5 py-1.5 text-right font-mono font-medium text-sky-300 whitespace-nowrap">
                    {fmtVolPct(row.ewma_vol)}
                  </td>
                  <td className="px-1.5 py-1.5 text-right font-mono text-amber-300 whitespace-nowrap">
                    {fmtVolPct(row.garch_vol)}
                  </td>
                  <td className="px-1.5 py-1.5 text-right font-mono text-neg whitespace-nowrap">
                    {fmtMaxDd(row.max_dd_1y)}
                  </td>
                  <td className="py-1.5 pl-1.5 pr-2 text-right whitespace-nowrap">
                    <span
                      title={regimeMeta.label}
                      className={cn('rounded border px-1 py-0.5 text-[10px] font-medium', regimeMeta.chip)}
                    >
                      {regimeMeta.shortLabel}
                    </span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
