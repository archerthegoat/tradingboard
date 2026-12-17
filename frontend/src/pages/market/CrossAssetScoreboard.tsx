import { useQuery } from '@tanstack/react-query'
import { Activity, ArrowUpRight } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type CrossAssetClassKey,
  type CrossAssetRowModel,
  type CrossAssetVolRegime,
  macroChartsQuery,
  macroVolDrilldownQuery,
} from '@/api/queries'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CHART_COLORS } from '@/components/charts/chartTheme'
import { type ChartPriceLine, type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { ChartCard, MethodologyPopover, Section, Segmented, SortHeader, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, percent, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { fmtPct, isNum, zipPoints } from './marketFormat'
import { ToggleChip } from './marketUi'

type AssetClassFilter = 'all' | CrossAssetClassKey
type SortKey = 'ret_1w' | 'ret_1m' | 'ret_3m' | 'ret_1y' | 'tsmom_126' | 'ann_vol' | 'ewma_vol' | 'garch_vol' | 'max_dd_1y' | 'vol_regime'
type DrillWindow = '126' | '252' | '504'

const CLASS_LABELS: Record<CrossAssetClassKey, string> = {
  us_broad: '美股宽基',
  us_sector: '美股板块',
  rates: '美债利率',
  credit: '信用利差',
  precious_metals: '黄金贵金属',
  commodities_fx: '大宗与外汇',
  international: '国际权益',
}
const CLASS_KEYS: readonly AssetClassFilter[] = ['all', 'us_broad', 'us_sector', 'rates', 'credit', 'precious_metals', 'commodities_fx', 'international']
const DRILL_WINDOWS = [{ value: '126', label: '126d' }, { value: '252', label: '252d' }, { value: '504', label: '504d' }] as const

const REGIME_META: Record<CrossAssetVolRegime, { label: string; shortLabel: string; tone: StatusBadgeTone; rank: number }> = {
  low_vol: { label: '低波 (<P25)', shortLabel: '低波', tone: 'info', rank: 1 },
  normal_vol: { label: '常态 (P25–P75)', shortLabel: '常态', tone: 'pos', rank: 2 },
  high_vol: { label: '高波 (P75–P90)', shortLabel: '高波', tone: 'warn', rank: 3 },
  crisis: { label: '危机 (≥P90)', shortLabel: '危机', tone: 'neg', rank: 4 },
  unknown: { label: '数据不足', shortLabel: '数据不足', tone: 'neutral', rank: 0 },
}

type ColDef = { id: string; label: string; sortKey?: SortKey; extra?: boolean; title?: string; render: (r: CrossAssetRowModel) => React.ReactNode }

const METRIC_COLS: readonly ColDef[] = [
  { id: 'price', label: '价格', extra: true, render: (r) => <span className="text-primary">{price(r.price)}</span> },
  { id: 'w1', label: '1W', sortKey: 'ret_1w', extra: true, render: (r) => <span className={changeColor(r.ret_1w)}>{percent(r.ret_1w)}</span> },
  { id: 'm1', label: '1M', sortKey: 'ret_1m', render: (r) => <span className={changeColor(r.ret_1m)}>{percent(r.ret_1m)}</span> },
  { id: 'm3', label: '3M', sortKey: 'ret_3m', render: (r) => <span className={changeColor(r.ret_3m)}>{percent(r.ret_3m)}</span> },
  { id: 'y1', label: '1Y', sortKey: 'ret_1y', render: (r) => <span className={changeColor(r.ret_1y)}>{percent(r.ret_1y)}</span> },
  { id: 'tsmom', label: 'TSMOM', sortKey: 'tsmom_126', title: 'TSMOM(126)：近 126 个交易日累计涨跌幅', render: (r) => <span className={changeColor(r.tsmom_126)}>{percent(r.tsmom_126)}</span> },
  { id: 'ann', label: '年化波', sortKey: 'ann_vol', extra: true, render: (r) => <span className="text-secondary">{fmtPct(r.ann_vol)}</span> },
  { id: 'ewma', label: 'EWMA', sortKey: 'ewma_vol', render: (r) => <span className="font-medium text-info">{fmtPct(r.ewma_vol)}</span> },
  { id: 'garch', label: 'GARCH', sortKey: 'garch_vol', extra: true, render: (r) => <span className="text-warn">{fmtPct(r.garch_vol)}</span> },
  { id: 'dd', label: 'MaxDD', sortKey: 'max_dd_1y', render: (r) => <span className="text-neg">{isNum(r.max_dd_1y) ? `${(r.max_dd_1y > 0 ? -r.max_dd_1y : r.max_dd_1y).toFixed(1)}%` : '—'}</span> },
  {
    id: 'regime',
    label: '波动分期',
    sortKey: 'vol_regime',
    render: (r) => {
      const m = REGIME_META[r.vol_regime] ?? REGIME_META.unknown
      return <StatusBadge tone={m.tone} title={m.label}>{m.shortLabel}</StatusBadge>
    },
  },
]

export function CrossAssetScoreboard() {
  const { openQuickFact } = useQuickFact()
  const macroQuery = useQuery(macroChartsQuery('5Y'))
  const [classFilter, setClassFilter] = useState<AssetClassFilter>('all')
  const [sortKey, setSortKey] = useState<SortKey>('ret_1m')
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc')
  const [manualSymbol, setManualSymbol] = useState<string | null>(null)
  const [volWindow, setVolWindow] = useState<DrillWindow>('252')
  const [showAllCols, setShowAllCols] = useState(false)

  const rows = useMemo(() => macroQuery.data?.cross_asset_36 ?? [], [macroQuery.data?.cross_asset_36])
  const counts = useMemo(() => {
    const c: Record<AssetClassFilter, number> = { all: rows.length, us_broad: 0, us_sector: 0, rates: 0, credit: 0, precious_metals: 0, commodities_fx: 0, international: 0 }
    for (const r of rows) if (r.asset_class in c) c[r.asset_class] += 1
    return c
  }, [rows])

  const visibleRows = useMemo(() => {
    const base = classFilter === 'all' ? rows : rows.filter((r) => r.asset_class === classFilter)
    const sign = sortDir === 'desc' ? -1 : 1
    return [...base].sort((a, b) => {
      const av = sortKey === 'vol_regime' ? (REGIME_META[a.vol_regime]?.rank ?? 0) : a[sortKey]
      const bv = sortKey === 'vol_regime' ? (REGIME_META[b.vol_regime]?.rank ?? 0) : b[sortKey]
      if (av == null && bv == null) return a.symbol.localeCompare(b.symbol)
      if (av == null) return 1
      if (bv == null) return -1
      return av !== bv ? sign * (av - bv) : a.symbol.localeCompare(b.symbol)
    })
  }, [classFilter, rows, sortDir, sortKey])

  const activeSymbol = (manualSymbol && rows.some((r) => r.symbol === manualSymbol) ? manualSymbol : null) ?? rows.find((r) => r.symbol === 'SPY')?.symbol ?? visibleRows[0]?.symbol ?? 'SPY'
  const activeRow = rows.find((r) => r.symbol === activeSymbol)
  const drillQuery = useQuery(macroVolDrilldownQuery(activeSymbol, Number(volWindow)))

  const drillSeries = useMemo<ChartSeriesConfig[]>(() => {
    const d = drillQuery.data
    if (!d) return []
    const ewma = zipPoints(d.dates, d.ewma_vol_pct)
    const rv21 = zipPoints(d.dates, d.rv21_vol_pct)
    return [
      ...(ewma.length > 0 ? [{ id: 'ewma', label: 'EWMA', kind: 'line' as const, color: CHART_COLORS.info, glow: true, lineWidth: 2 as const, data: ewma, formatValue: (v: number) => `${v.toFixed(1)}%` }] : []),
      ...(rv21.length > 0 ? [{ id: 'rv21', label: '21d 实现波动', kind: 'line' as const, color: CHART_COLORS.benchB, lineStyle: 'dashed' as const, lineWidth: 1 as const, data: rv21, formatValue: (v: number) => `${v.toFixed(1)}%` }] : []),
    ]
  }, [drillQuery.data])

  const drillPriceLines = useMemo<ChartPriceLine[]>(
    () => (isNum(drillQuery.data?.garch_latest_pct) ? [{ price: drillQuery.data!.garch_latest_pct!, color: CHART_COLORS.warn, title: `GARCH ${drillQuery.data!.garch_latest_pct!.toFixed(1)}%`, lineStyle: 'dashed' }] : []),
    [drillQuery.data],
  )

  const drillZones = useMemo<ShadedZone[]>(
    () =>
      (drillQuery.data?.regime_zones ?? [])
        .filter((z) => z.regime === 'crisis' || z.regime === 'high_vol' || z.regime === 'low_vol')
        .map((z) => ({
          start: z.start,
          end: z.end,
          fill: z.regime === 'crisis' ? 'rgba(244, 63, 94, 0.12)' : z.regime === 'high_vol' ? 'rgba(245, 158, 11, 0.08)' : 'rgba(56, 189, 248, 0.05)',
          label: z.regime === 'crisis' ? z.label : undefined,
          labelColor: 'rgba(251, 113, 133, 0.85)',
        })),
    [drillQuery.data?.regime_zones],
  )

  if (macroQuery.isPending) {
    return (
      <section aria-label="跨资产 ETF 记分牌" className="tb-glass rounded-xl p-4 text-table text-secondary">
        正在加载跨资产动量与因果波动记分牌…
      </section>
    )
  }
  if (macroQuery.isError || !macroQuery.data || rows.length === 0) {
    return (
      <section aria-label="跨资产 ETF 记分牌" className="tb-glass flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-3 text-table text-secondary">
        <span className="inline-flex items-center gap-2">
          <Activity className="h-4 w-4 text-muted" aria-hidden="true" />
          <span>{macroQuery.isError ? macroQuery.error.message : '跨资产 ETF 序列暂未就绪，请切换查看期权 IV 或相关性矩阵。'}</span>
        </span>
      </section>
    )
  }

  const cols = showAllCols ? METRIC_COLS : METRIC_COLS.filter((c) => !c.extra)
  const activeRegime = activeRow ? (REGIME_META[activeRow.vol_regime] ?? REGIME_META.unknown) : null

  return (
    <Section
      ariaLabel="跨资产 ETF 记分牌"
      title={`跨资产动量与因果波动记分牌（共 ${rows.length} 只跨资产 ETF）`}
      subtitle={`截至 ${macroQuery.data.as_of ?? '—'}`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <ToggleChip active={showAllCols} onClick={() => setShowAllCols((v) => !v)}>{showAllCols ? '精简 8 列' : '展开全部 12 列'}</ToggleChip>
          <MethodologyPopover
            label="口径"
            title="跨资产记分牌与因果波动口径"
            items={[
              {
                label: '下钻与速览',
                detail: '点击任意行切换上方 252 日因果波动率下钻图，点击代码徽章打开标的速览抽屉。',
              },
              {
                label: '因果动量与波动',
                detail: 'TSMOM(126) 为近 126 个交易日累计涨跌幅；EWMA、21d 实现波动与 GARCH(1,1) 严格按历史点时递推。',
              },
            ]}
          />
        </div>
      }
      glass
    >
      <div role="group" aria-label="资产类别筛选" className="flex flex-wrap items-center gap-1.5">
        {CLASS_KEYS.map((key) => {
          const count = counts[key]
          if (key !== 'all' && count === 0) return null
          const active = classFilter === key
          return (
            <button
              key={key}
              type="button"
              aria-pressed={active}
              onClick={() => setClassFilter(key)}
              className={cn(
                'inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs whitespace-nowrap transition-colors',
                active ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200' : 'border-border bg-canvas text-secondary hover:border-border-strong hover:text-primary',
              )}
            >
              <span>{key === 'all' ? '全部' : CLASS_LABELS[key]}</span>
              <span className="font-mono tabular-nums opacity-75">{count}</span>
            </button>
          )
        })}
      </div>

      <div role="region" aria-label="跨资产因果波动率下钻图">
        <ChartCard
          glass
          title={
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => openQuickFact(activeSymbol)}
                title={`打开 ${activeSymbol} 标的速览`}
                className="inline-flex items-center gap-1 rounded border border-sky-500/35 bg-sky-500/14 px-2 py-0.5 font-mono text-xs font-semibold text-info hover:bg-sky-500/24"
              >
                <span>{activeSymbol}</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
              {activeRow && (
                <>
                  <span className="text-table font-medium text-primary">{activeRow.name}</span>
                  <StatusBadge tone="neutral">{CLASS_LABELS[activeRow.asset_class]}</StatusBadge>
                  {activeRegime && <StatusBadge tone={activeRegime.tone}>{activeRegime.label}</StatusBadge>}
                </>
              )}
            </div>
          }
          subtitle={activeRow ? `EWMA ${fmtPct(activeRow.ewma_vol)} · GARCH ${fmtPct(activeRow.garch_vol)} · 年化 ${fmtPct(activeRow.ann_vol)}` : undefined}
          actions={<Segmented ariaLabel="波动下钻窗口" value={volWindow} options={DRILL_WINDOWS} onChange={setVolWindow} size="xs" />}
        >
          <LightweightChartWrapper
            series={drillSeries}
            height={252}
            priceLines={drillPriceLines}
            zones={drillZones}
            testId="cross-asset-vol-drilldown"
            emptyMessage={drillQuery.isPending ? `正在加载 ${activeSymbol} ${volWindow}日 因果波动序列…` : `暂无 ${activeSymbol} 因果波动下钻序列`}
            className="rounded-none border-0"
          />
        </ChartCard>
      </div>

      <div className="overflow-x-auto rounded-md border border-border bg-canvas/70">
        <table className="w-full border-collapse text-table tabular-nums">
          <thead className="sticky top-0 z-10 bg-surface text-xs text-secondary">
            <tr className="border-b border-border">
              <th className="h-9 px-3 text-left font-medium whitespace-nowrap">标的</th>
              {cols.map((c) => (
                <th key={c.id} title={c.title} className="h-9 px-2.5 text-right font-medium whitespace-nowrap last:px-3">
                  {c.sortKey ? (
                    <SortHeader
                      label={c.label}
                      active={sortKey === c.sortKey}
                      direction={sortDir}
                      onClick={() => (sortKey === c.sortKey ? setSortDir((d) => (d === 'desc' ? 'asc' : 'desc')) : (setSortKey(c.sortKey!), setSortDir('desc')))}
                    />
                  ) : c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visibleRows.map((row) => {
              const selected = row.symbol === activeSymbol
              return (
                <tr
                  key={row.symbol}
                  data-etf-symbol={row.symbol}
                  aria-selected={selected}
                  onClick={() => setManualSymbol(row.symbol)}
                  className={cn(
                    'h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors',
                    selected ? 'bg-hover ring-1 ring-inset ring-sky-400/40' : 'even:bg-elevated/35 hover:bg-hover/60',
                  )}
                >
                  <td className="px-3 py-2 whitespace-nowrap">
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={(e) => { e.stopPropagation(); openQuickFact(row.symbol) }}
                        title={`打开 ${row.symbol} 标的速览`}
                        className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs font-semibold text-primary hover:border-sky-400/60 hover:text-info"
                      >
                        {row.symbol}
                      </button>
                      <span className="max-w-[150px] truncate text-secondary" title={row.name}>{row.name}</span>
                      <StatusBadge tone="neutral">{CLASS_LABELS[row.asset_class]}</StatusBadge>
                    </div>
                  </td>
                  {cols.map((c) => (
                    <td key={c.id} className="px-2.5 py-2 text-right font-mono whitespace-nowrap last:px-3">
                      {c.render(row)}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </Section>
  )
}
