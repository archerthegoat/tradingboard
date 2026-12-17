import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Info } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CotRow,
  type EtfFlowProxyPanel,
  type EtfFlowProxyRow,
  marketQuery,
  type Period,
  sectorQuery,
  type SectorRow,
  type SectorsScreen,
  sectorsQuery,
  type Trail,
  volatilityQuery,
} from '@/api/queries'
import {
  DataTable,
  type DataTableColumn,
  Disclosure,
  MethodologyPopover,
  PageSkeleton,
  Segmented,
  SortHeader,
  StatusBadge,
} from '@/components/Primitives'
import { RrgChart, type RrgScale } from '@/components/RrgChart'
import { changeColor, money, percent, ratio } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { formatShortDate } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { fmtPct, isNum } from '@/pages/market/marketFormat'
import { SectorDrawer } from './SectorDrawer'
import { SectorMomentumScatter } from './SectorMomentumScatter'
import { basketShortName, formatBasketTooltip } from './sectorDisplay'
import { QUADRANT_STYLE, strength } from './sectorStyles'

const SORT_KEYS = ['rel_1w', 'median_1w', 'rel_1m', 'rel_3m', 'breadth_ema20_pct'] as const
type SortKey = (typeof SORT_KEYS)[number]
type StretchSortKey = 'ext50_pct' | 'ext200_pct' | 'sigma_200d' | 'rv20_pct' | 'rv20_rv60_ratio' | 'rel63_pct'
type TableMode = 'strength' | 'stretch'
const GROUP_KEYS = ['themes', 'xl', 'styles'] as const
type GroupKey = (typeof GROUP_KEYS)[number]
const CLUSTER_KEYS = ['all', 'ai_infra', 'software_frontier', 'consumer_defense', 'cyclical_bio'] as const
type ClusterFilter = (typeof CLUSTER_KEYS)[number]
type RightViewMode = 'rrg' | 'scatter' | 'detail'
type TrailPrefs = { periodByGroup: Record<GroupKey, 'day' | 'week'>; weeks: number; days: number; scale?: RrgScale }

const TABS = [
  { value: 'themes', label: '核心赛道' },
  { value: 'xl', label: '标准 11' },
  { value: 'styles', label: '风格' },
] as const
const CLUSTER_PILLS: readonly { value: ClusterFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'ai_infra', label: 'AI底座' },
  { value: 'software_frontier', label: '软件前沿' },
  { value: 'consumer_defense', label: '消费防御' },
  { value: 'cyclical_bio', label: '周期国防' },
]
const DEFAULT_TRAIL: TrailPrefs = { periodByGroup: { xl: 'week', themes: 'day', styles: 'day' }, weeks: 2, days: 3, scale: 'balanced' }

const fmtRank = (r: number | null | undefined) => (isNum(r) ? `${r.toFixed(0)}%` : 'N/A')
const fmtSigma = (v: number | null | undefined) => (isNum(v) ? `${v > 0 ? '+' : ''}${v.toFixed(2)}σ` : '—')

const COT_COLS: readonly DataTableColumn<CotRow>[] = [
  { id: 'sym', header: '合约', render: (r) => <><span className="font-mono font-medium text-primary">{r.symbol}</span><span className="ml-2 text-secondary">{r.label}</span></> },
  { id: 'net', header: '非商业净头寸', numeric: true, render: (r) => <span className={changeColor(r.net)}>{r.net == null ? '—' : `${r.net > 0 ? '+' : ''}${Math.round(r.net).toLocaleString('en-US')}`}</span> },
  { id: 'pct', header: '3 年分位', numeric: true, render: (r) => <span className="text-secondary">{r.percentile == null ? '—' : `${r.percentile.toFixed(0)}%`}</span> },
  { id: 'crowd', header: '拥挤度', render: (r) => (r.crowd ? <StatusBadge tone={r.crowd === '空头拥挤' ? 'neg' : 'warn'}>{r.crowd}</StatusBadge> : r.percentile != null ? <span className="text-secondary">中性</span> : <span className="text-muted">—</span>) },
  { id: 'asof', header: '截至', numeric: true, render: (r) => <span className="text-xs text-muted">{r.as_of ?? '—'}</span> },
]

const FLOW_COLS: readonly DataTableColumn<EtfFlowProxyRow>[] = [
  { id: 'sym', header: 'ETF', render: (r) => <><span className="font-mono font-medium text-primary">{r.symbol}</span><span className="ml-2 text-secondary">{r.label}</span></> },
  { id: 'net', header: '当日大单净额', numeric: true, render: (r) => <span className={cn('font-medium', changeColor(r.large_net))}>{money(r.large_net)}</span> },
  { id: 'n5', header: '5日累计', numeric: true, render: (r) => <span className={changeColor(r.large_net_5d)}>{money(r.large_net_5d)}</span> },
  { id: 'share', header: '大单占比', numeric: true, render: (r) => <span className="text-secondary">{fmtPct(r.large_share_pct)}</span> },
  { id: 'asof', header: '截至', numeric: true, render: (r) => <span className="text-xs text-muted">{r.as_of ?? '—'}</span> },
]

function subscribeDesktopXl(cb: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const mq = window.matchMedia('(min-width: 1280px)')
  mq.addEventListener('change', cb)
  return () => mq.removeEventListener('change', cb)
}

function useIsDesktopXl(): boolean {
  return useSyncExternalStore(
    subscribeDesktopXl,
    () => (typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia('(min-width: 1280px)').matches : true),
    () => true,
  )
}

function sortDescNullLast<T>(items: readonly T[], get: (x: T) => number | null | undefined): T[] {
  return [...items].sort((a, b) => {
    const av = get(a)
    const bv = get(b)
    if (av == null && bv == null) return 0
    if (av == null) return 1
    if (bv == null) return -1
    return bv - av
  })
}

export function SectorsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(sectorsQuery)
  const market = useQuery(marketQuery)
  const vol = useQuery(volatilityQuery)
  const isDesktop = useIsDesktopXl()
  const [searchParams, setSearchParams] = useSearchParams()

  const rawGroup = searchParams.get('group')?.trim() ?? null
  const group: GroupKey = rawGroup && (GROUP_KEYS as readonly string[]).includes(rawGroup) ? (rawGroup as GroupKey) : 'themes'
  const rawCluster = searchParams.get('cluster')?.trim() ?? null
  const parsedCluster: ClusterFilter = rawCluster && (CLUSTER_KEYS as readonly string[]).includes(rawCluster) ? (rawCluster as ClusterFilter) : 'all'
  const parsedSymbol = (searchParams.get('symbol') ?? searchParams.get('etf'))?.trim().toUpperCase() || null
  const rawSort = searchParams.get('sort')?.trim() ?? null
  const parsedSort: SortKey = rawSort && (SORT_KEYS as readonly string[]).includes(rawSort) ? (rawSort as SortKey) : 'rel_1w'

  const data = query.data
  const symbolOwnerGroup = useMemo<GroupKey | null>(() => {
    if (!data || !parsedSymbol) return null
    const req = data.groups.find((g) => g.key === group)
    if (req?.rows.some((r) => r.symbol.toUpperCase() === parsedSymbol)) return req.key as GroupKey
    return (data.groups.find((g) => g.rows.some((r) => r.symbol.toUpperCase() === parsedSymbol))?.key as GroupKey) ?? null
  }, [data, group, parsedSymbol])

  const selected = data ? (symbolOwnerGroup ? parsedSymbol : null) : parsedSymbol
  const effectiveGroup: GroupKey = symbolOwnerGroup ?? group
  const selCluster = data && selected && effectiveGroup === 'themes' ? data.groups.find((g) => g.key === 'themes')?.rows.find((r) => r.symbol.toUpperCase() === selected)?.cluster ?? null : null
  const effectiveCluster: ClusterFilter = effectiveGroup === 'themes' && !(data && parsedCluster !== 'all' && selected && selCluster !== parsedCluster) ? parsedCluster : 'all'
  const sort: SortKey = effectiveGroup === 'styles' && (parsedSort === 'median_1w' || parsedSort === 'breadth_ema20_pct') ? 'rel_1w' : parsedSort

  const [tableMode, setTableMode] = useState<TableMode>('strength')
  const [stretchSort, setStretchSort] = useState<StretchSortKey | null>(null)
  const [detailPeriod, setDetailPeriod] = useLocalStorageState<Period>('tb.sectors.detailPeriod', 'day')
  const [trailPrefs, setTrailPrefs] = useLocalStorageState<TrailPrefs>('tb.sectors.trail', DEFAULT_TRAIL)
  const [hovered, setHovered] = useState<string | null>(null)
  const [idleChart, setIdleChart] = useState<'rrg' | 'scatter'>('rrg')
  const [override, setOverride] = useState<{ symbol: string; view: 'rrg' | 'scatter' } | null>(null)
  const rightTab: RightViewMode = selected ? (override?.symbol === selected ? override.view : 'detail') : idleChart

  const patchParams = useCallback(
    (patch: { group?: GroupKey; cluster?: ClusterFilter; symbol?: string | null; sort?: SortKey }) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('etf')
          if (patch.group !== undefined) {
            if (patch.group === 'themes') next.delete('group')
            else next.set('group', patch.group)
            if (patch.group !== 'themes') next.delete('cluster')
          }
          if (patch.cluster !== undefined) {
            if (patch.cluster === 'all') next.delete('cluster')
            else next.set('cluster', patch.cluster)
          }
          if (patch.symbol !== undefined) {
            if (!patch.symbol) next.delete('symbol')
            else next.set('symbol', patch.symbol)
          }
          if (patch.sort !== undefined) {
            if (patch.sort === 'rel_1w') next.delete('sort')
            else next.set('sort', patch.sort)
          }
          return next
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )

  useEffect(() => {
    const d = new URLSearchParams(searchParams)
    d.delete('etf')
    if (effectiveGroup === 'themes') {
      if (searchParams.get('group') !== 'themes') d.delete('group')
    } else d.set('group', effectiveGroup)
    if (effectiveCluster === 'all') d.delete('cluster')
    else d.set('cluster', effectiveCluster)
    if (!selected) d.delete('symbol')
    else d.set('symbol', selected)
    if (sort === 'rel_1w') d.delete('sort')
    else d.set('sort', sort)
    if (d.toString() !== searchParams.toString()) setSearchParams(d, { replace: true })
  }, [effectiveCluster, effectiveGroup, searchParams, selected, setSearchParams, sort])

  const selectSymbol = useCallback(
    (sym: string | null) => {
      patchParams({ symbol: sym })
      if (sym) setOverride(null)
      else setHovered(null)
    },
    [patchParams],
  )

  useEscHandler(ESC_PRIORITY.INSPECTOR, isDesktop && Boolean(selected) && rightTab !== 'detail', () => selectSymbol(null))

  const clusterCounts = useMemo(() => {
    const c: Record<ClusterFilter, number> = { all: 0, ai_infra: 0, software_frontier: 0, consumer_defense: 0, cyclical_bio: 0 }
    const themes = data?.groups.find((g) => g.key === 'themes')
    if (!themes) return c
    c.all = themes.rows.length
    for (const r of themes.rows) if (r.cluster && r.cluster in c) c[r.cluster as ClusterFilter] += 1
    return c
  }, [data])

  const activeGroup = useMemo(() => {
    const found = data?.groups.find((g) => g.key === effectiveGroup)
    if (!found) return null
    const base = effectiveGroup === 'themes' && effectiveCluster !== 'all' ? found.rows.filter((r) => r.cluster === effectiveCluster) : found.rows
    const rows = tableMode === 'stretch' ? (stretchSort ? sortDescNullLast(base, (r) => r.stretch?.[stretchSort]) : base) : sortDescNullLast(base, (r) => r[sort])
    return { ...found, rows }
  }, [data, effectiveCluster, effectiveGroup, sort, stretchSort, tableMode])

  const rowKeys = useMemo(() => activeGroup?.rows.map((r) => r.symbol) ?? [], [activeGroup])
  const { cursorKey, rowRef, scrollRow } = useRowCursor({ keys: rowKeys, selected, onSelect: selectSymbol, enabled: Boolean(data) })
  useEffect(() => { if (selected && rowKeys.includes(selected)) scrollRow(selected) }, [rowKeys, scrollRow, selected])

  if (query.isPending) return <PageSkeleton variant="sectors" />
  if (query.isError || !data) {
    return (
      <section aria-label="板块读取异常" className="rounded-lg border border-dashed border-border bg-surface p-4 text-table text-neg">
        {query.error?.message ?? '板块页读取失败'}
      </section>
    )
  }

  const period = trailPrefs.periodByGroup[effectiveGroup] ?? (effectiveGroup === 'xl' ? 'week' : 'day')
  const length = period === 'week' ? trailPrefs.weeks : trailPrefs.days
  const rrgScale: RrgScale = trailPrefs.scale === 'linear' ? 'linear' : 'balanced'
  const visibleSet = new Set(rowKeys)
  const trails = data.trails.filter(
    (t) => t.group === effectiveGroup && t.period === period && (effectiveGroup !== 'themes' || effectiveCluster === 'all' || visibleSet.has(t.symbol)),
  )
  const trailBySym = new Map<string, Trail>(trails.map((t) => [t.symbol.toUpperCase(), t]))
  const pw = data.pullback_window
  const Heading = embedded ? 'h2' : 'h1'

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1440px] p-4')}>
      <section aria-label="顶部" className="tb-glass flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-2.5">
        <div className="flex flex-wrap items-center gap-3">
          <Heading className="text-heading font-semibold text-primary">板块轮动</Heading>
          <Segmented
            ariaLabel="板块组"
            value={effectiveGroup}
            options={TABS}
            onChange={(next) => {
              const clear = Boolean(selected && symbolOwnerGroup !== next)
              patchParams(clear ? { group: next, cluster: 'all', symbol: null } : { group: next, cluster: 'all' })
              if (clear) { setOverride(null); setHovered(null) }
            }}
            size="xs"
          />
          {pw?.active && (
            <StatusBadge tone={pw.phase === 'rebound' ? 'info' : 'warn'} title={`SPX 回调窗口：${pw.t_high ?? '—'} → ${pw.t_low ?? '—'} · 距顶 ${pw.sessions_since_high ?? '—'} 交易日`}>
              <span aria-label="大盘回调窗口状态">
                SPX 回调·{pw.phase === 'rebound' ? '反弹期' : '下跌期'} {percent(pw.spx_drawdown_pct)}
                {pw.phase === 'rebound' && pw.spx_rebound_pct != null ? ` / ${percent(pw.spx_rebound_pct)}` : ''}
              </span>
            </StatusBadge>
          )}
        </div>
        <MethodologyPopover
          label="口径"
          title="板块强弱、伸展分位与 RRG 口径"
          items={[
            {
              label: '相对强弱与 RRG',
              detail: `截至 ${data.as_of ?? '—'} · RRG ${data.rrg_version} · 篮子 ${data.basket_version}。相对强弱 = 区间涨跌幅 − SPY 涨跌幅。`,
            },
            {
              label: '伸展分位（客观描述）',
              detail: `伸展规则 ${data.stretch_version ?? 'stretch-v1'} 为客观历史扩展分位，仅描述当前偏离状态，不构成反转预测或交易信号。`,
            },
            {
              label: '大单流向代理边界',
              detail: '盘中大单净额仅作流动性活跃度代理，不代表 ETF 一级市场官方申赎净流入。',
            },
          ]}
        />
      </section>

      <div className="grid items-start gap-4 xl:grid-cols-2">
        <RankingTable
          data={data}
          effectiveGroup={effectiveGroup}
          cluster={effectiveCluster}
          clusterCounts={clusterCounts}
          onClusterChange={(next) => {
            const themes = data.groups.find((g) => g.key === 'themes')
            const keep = !selected || next === 'all' || Boolean(themes?.rows.some((r) => r.symbol.toUpperCase() === selected && r.cluster === next))
            patchParams(keep ? { cluster: next } : { cluster: next, symbol: null })
            if (!keep) { setOverride(null); setHovered(null) }
          }}
          rows={activeGroup?.rows ?? []}
          tableMode={tableMode}
          onTableModeChange={setTableMode}
          rrgPeriod={period}
          trailBySym={trailBySym}
          sort={sort}
          onSort={(k) => patchParams({ sort: k })}
          stretchSort={stretchSort}
          onStretchSort={(k) => setStretchSort((c) => (c === k ? null : k))}
          onResetStretchSort={() => setStretchSort(null)}
          selected={selected}
          cursorKey={cursorKey}
          hovered={hovered}
          detailPeriod={detailPeriod}
          rowRef={rowRef}
          onHover={setHovered}
          onSelect={selectSymbol}
        />

        <div className="flex flex-col gap-3 xl:sticky xl:top-3">
          {isDesktop && selected ? (
            <div className="flex items-center justify-between gap-2">
              <Segmented<RightViewMode>
                ariaLabel="右栏视图"
                value={rightTab}
                options={[{ value: 'rrg', label: 'RRG' }, { value: 'scatter', label: '动量散点' }, { value: 'detail', label: `详情 · ${basketShortName(selected) ?? selected}` }]}
                onChange={(n) => (n === 'detail' ? setOverride(null) : (setOverride({ symbol: selected, view: n }), setIdleChart(n)))}
                size="xs"
              />
              <span className="text-xs text-muted">↑/↓ 切换 · Esc 返回</span>
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2">
              <Segmented<'rrg' | 'scatter'> ariaLabel="轮动图表切换" value={idleChart} options={[{ value: 'rrg', label: 'RRG 轮动' }, { value: 'scatter', label: '1M vs 3M 动量散点' }]} onChange={setIdleChart} size="xs" />
              <span className="text-xs text-muted">悬停联动 · 点击开详情</span>
            </div>
          )}

          {isDesktop && selected && rightTab === 'detail' ? (
            <SectorDrawer symbol={selected} period={detailPeriod} onPeriodChange={setDetailPeriod} variant="docked" onClose={() => selectSymbol(null)} />
          ) : rightTab === 'scatter' ? (
            <section aria-label="板块动量散点" className="tb-glass rounded-xl p-3.5">
              <SectorMomentumScatter rows={activeGroup?.rows ?? []} hovered={hovered} selected={selected} onHover={setHovered} onSelect={selectSymbol} />
            </section>
          ) : (
            <section aria-label="RRG 轮动" className="tb-glass flex flex-col gap-3 rounded-xl p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <Segmented ariaLabel="四象限周期" value={period} options={[{ value: 'day', label: '日线' }, { value: 'week', label: '周线' }]} onChange={(n) => setTrailPrefs((p) => ({ ...p, periodByGroup: { ...p.periodByGroup, [effectiveGroup]: n } }))} size="xs" />
                  <Segmented ariaLabel="RRG坐标" value={rrgScale} options={[{ value: 'balanced', label: '均衡' }, { value: 'linear', label: '线性' }]} onChange={(n) => setTrailPrefs((p) => ({ ...p, scale: n }))} size="xs" />
                </div>
                <label className="flex items-center gap-2 text-secondary tabular-nums">
                  <span>轨迹 {length} {period === 'week' ? '周' : '日'}</span>
                  <input type="range" aria-label="轨迹长度" className="w-20 accent-sky-400" min={period === 'week' ? 2 : 3} max={period === 'week' ? 8 : 20} value={length} onChange={(e) => setTrailPrefs((p) => (period === 'week' ? { ...p, weeks: Number(e.target.value) } : { ...p, days: Number(e.target.value) }))} />
                </label>
              </div>
              <RrgChart trails={trails} count={length} scale={rrgScale} hovered={hovered} selected={selected} onHover={setHovered} onSelect={selectSymbol} />
              <p className="text-xs text-muted">{TABS.find((t) => t.value === effectiveGroup)?.label} · {period === 'week' ? '周线' : '日线'}（基准 SPY · {rrgScale === 'balanced' ? '均衡坐标' : '线性坐标'}）</p>
            </section>
          )}
        </div>
      </div>

      <SmartMoneyDisclosure cotNote={market.data?.positioning.note} cotRows={market.data?.positioning.rows} cotLoading={market.isPending} cotError={market.isError} flowPanel={vol.data?.etf_flow_proxy} flowLoading={vol.isPending} flowError={vol.isError} />
    </div>
  )

  const overlay = !isDesktop && selected ? <SectorDrawer symbol={selected} period={detailPeriod} onPeriodChange={setDetailPeriod} variant="overlay" onClose={() => selectSymbol(null)} /> : null
  return embedded ? <>{content}{overlay}</> : <main className="tb-warroom-bg min-h-0 flex-1 overflow-y-auto bg-canvas">{content}{overlay}</main>
}

function RankingTable(p: {
  data: SectorsScreen; effectiveGroup: GroupKey; cluster: ClusterFilter; clusterCounts: Record<ClusterFilter, number>; onClusterChange: (c: ClusterFilter) => void
  rows: SectorRow[]; tableMode: TableMode; onTableModeChange: (m: TableMode) => void; rrgPeriod: 'day' | 'week'; trailBySym: Map<string, Trail>
  sort: SortKey; onSort: (k: SortKey) => void; stretchSort: StretchSortKey | null; onStretchSort: (k: StretchSortKey) => void; onResetStretchSort: () => void
  selected: string | null; cursorKey: string | null; hovered: string | null; detailPeriod: Period; rowRef: (k: string) => (el: HTMLElement | null) => void
  onHover: (s: string | null) => void; onSelect: (s: string) => void
}) {
  const qc = useQueryClient()
  const showBreadth = p.effectiveGroup !== 'styles'
  const rankMode = p.sort === 'median_1w' ? 'median' : p.sort === 'rel_1w' ? 'cw' : 'other'
  const customBaskets = p.rows.filter((r) => r.stretch?.is_custom_basket)

  const stretchHeaders: readonly { key: StretchSortKey; label: string }[] = [
    { key: 'ext50_pct', label: '50日伸展' }, { key: 'ext200_pct', label: '200日伸展' }, { key: 'sigma_200d', label: '200日 σ' },
    { key: 'rv20_pct', label: 'RV20' }, { key: 'rv20_rv60_ratio', label: 'RV20/60' }, { key: 'rel63_pct', label: '63日相对' },
  ]

  return (
    <section aria-label={p.tableMode === 'stretch' ? '伸展与波动分位卡' : '强弱排名'} className="tb-glass overflow-hidden rounded-xl">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-canvas/75 px-3 py-2">
        <div className="flex flex-wrap items-center gap-2">
          <Segmented ariaLabel="板块表格视角" value={p.tableMode} options={[{ value: 'strength', label: '强弱' }, { value: 'stretch', label: '伸展分位' }]} onChange={p.onTableModeChange} size="xs" />
          {p.tableMode === 'strength' && p.effectiveGroup === 'themes' && (
            <Segmented<'cw' | 'median' | 'other'> ariaLabel="排序口径" value={rankMode} options={[{ value: 'cw', label: 'Capped-CW' }, { value: 'median', label: 'Median' }]} onChange={(n) => p.onSort(n === 'median' ? 'median_1w' : 'rel_1w')} size="xs" />
          )}
          {p.tableMode === 'stretch' && p.stretchSort && (
            <button type="button" onClick={p.onResetStretchSort} className="rounded border border-border-strong bg-surface px-2 py-0.5 text-xs text-primary hover:bg-hover">
              恢复默认排序
            </button>
          )}
        </div>
        {p.effectiveGroup === 'themes' && (
          <div role="group" aria-label="赛道集群筛选" className="flex flex-wrap items-center gap-1">
            {CLUSTER_PILLS.map((pill) => (
              <button
                key={pill.value}
                type="button"
                aria-pressed={p.cluster === pill.value}
                onClick={() => p.onClusterChange(pill.value)}
                className={cn(
                  'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs whitespace-nowrap transition-colors',
                  p.cluster === pill.value ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200' : 'border-border bg-surface text-secondary hover:text-primary',
                )}
              >
                <span>{pill.label}</span>
                {p.clusterCounts[pill.value] > 0 && <span className="font-mono tabular-nums opacity-75">{p.clusterCounts[pill.value]}</span>}
              </button>
            ))}
          </div>
        )}
      </div>

      {p.tableMode === 'stretch' && customBaskets.length > 0 && (
        <div role="note" aria-label="2026 自定义篮子说明" className="border-b border-border bg-elevated px-3 py-2 text-xs text-secondary">
          <strong className="font-medium text-primary">{customBaskets.find((r) => r.stretch?.basket_caveat)?.stretch?.basket_caveat ?? '2026 篮子 · 仅描述现状（含选股幸存者偏差，不作历史预测）'}</strong>
          <span className="ml-2 text-muted">分位仅在全成员齐备且 ≥{p.data.stretch_min_obs ?? 252} 交易日计算，不足显示 N/A</span>
        </div>
      )}

      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-table tabular-nums" aria-activedescendant={p.cursorKey ? `sector-row-${p.cursorKey}` : undefined}>
          <thead className="sticky top-0 z-10 bg-surface text-xs text-secondary">
            <tr className="border-b border-border">
              <th className="h-9 px-3 text-left font-medium">板块</th>
              {p.tableMode === 'strength' ? (
                <>
                  <th className="h-9 px-2.5 text-right font-medium"><SortHeader label={p.sort === 'median_1w' ? '中位1W' : '1W'} active={p.sort === 'rel_1w' || p.sort === 'median_1w'} onClick={() => p.onSort(p.sort === 'median_1w' ? 'median_1w' : 'rel_1w')} /></th>
                  <th className="h-9 px-2.5 text-right font-medium"><SortHeader label="1M" active={p.sort === 'rel_1m'} onClick={() => p.onSort('rel_1m')} /></th>
                  <th className="h-9 px-2.5 text-right font-medium"><SortHeader label="3M" active={p.sort === 'rel_3m'} onClick={() => p.onSort('rel_3m')} /></th>
                  {showBreadth && <th className="h-9 px-2.5 text-right font-medium"><SortHeader label="广度" active={p.sort === 'breadth_ema20_pct'} onClick={() => p.onSort('breadth_ema20_pct')} /></th>}
                  <th className="h-9 px-3 text-right font-medium whitespace-nowrap">RRG ({p.rrgPeriod === 'week' ? '周线' : '日线'})</th>
                </>
              ) : stretchHeaders.map((h) => (
                <th key={h.key} className="h-9 px-2 text-right font-medium last:px-3"><SortHeader label={h.label} active={p.stretchSort === h.key} onClick={() => p.onStretchSort(h.key)} /></th>
              ))}
            </tr>
          </thead>
          <tbody>
            {p.rows.map((row) => {
              const sel = p.selected === row.symbol
              const shortName = basketShortName(row.symbol)
              const quad = p.trailBySym.get(row.symbol.toUpperCase())?.quadrant ?? row.quadrant
              const st = row.stretch
              const w1 = p.sort === 'median_1w' ? row.median_1w : row.rel_1w
              return (
                <tr
                  key={row.symbol}
                  id={`sector-row-${row.symbol}`}
                  data-symbol={row.symbol}
                  data-stretch-symbol={p.tableMode === 'stretch' ? row.symbol : undefined}
                  ref={p.rowRef(row.symbol)}
                  aria-selected={sel}
                  onClick={() => p.onSelect(row.symbol)}
                  onMouseEnter={() => { p.onHover(row.symbol); void qc.prefetchQuery(sectorQuery(row.symbol, p.detailPeriod)) }}
                  onMouseLeave={() => p.onHover(null)}
                  className={cn('h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors', sel ? 'bg-hover ring-1 ring-inset ring-sky-400/40' : p.hovered === row.symbol ? 'bg-hover/70' : p.cursorKey === row.symbol ? 'bg-elevated' : 'hover:bg-hover/50')}
                >
                  <td className="px-3 py-2 whitespace-nowrap">
                    <span className="inline-flex items-center gap-1.5">
                      {shortName ? <span className="font-medium text-primary" title={formatBasketTooltip(row.symbol, row.label)}>{shortName}</span> : <><span className="font-mono font-medium text-primary">{row.symbol}</span><span className="text-secondary">{row.label}</span></>}
                      {row.is_local_hype && (
                        <StatusBadge tone="warn" title={`情绪股贡献 ${row.hype_share_1w != null ? `${(row.hype_share_1w * 100).toFixed(0)}%` : '—'}`}>
                          <span aria-label="局部情绪警报">🔥情绪</span>
                        </StatusBadge>
                      )}
                      {p.tableMode === 'stretch' && st?.is_custom_basket && <StatusBadge tone="neutral" title={st.basket_caveat ?? '2026 篮子·仅现状'}>2026 篮子·仅现状</StatusBadge>}
                      {p.tableMode === 'strength' && row.weighting_mode === 'equal_weight_fallback' && <StatusBadge tone="neutral" title="市值覆盖历史不足，回退等权基准">EW</StatusBadge>}
                      {row.gap && <span title={row.gap} aria-label={`数据缺口：${row.gap}`} className="inline-flex text-muted hover:text-primary"><Info className="h-3.5 w-3.5" aria-hidden="true" /></span>}
                    </span>
                  </td>
                  {p.tableMode === 'strength' ? (
                    <>
                      <td className="px-2.5 py-2 text-right font-mono" style={strength(w1)}>{percent(w1)}</td>
                      <td className="px-2.5 py-2 text-right font-mono" style={strength(row.rel_1m)}>{percent(row.rel_1m)}</td>
                      <td className="px-2.5 py-2 text-right font-mono" style={strength(row.rel_3m)}>{percent(row.rel_3m)}</td>
                      {showBreadth && <td className="px-2.5 py-2 text-right font-mono text-secondary">{row.breadth_ema20_pct != null ? `${Math.round(row.breadth_ema20_pct)}%` : '—'}</td>}
                      <td className="px-3 py-2 text-right whitespace-nowrap">
                        {quad ? <span className={cn('rounded px-2 py-0.5 text-xs font-medium', QUADRANT_STYLE[quad])}>{quad}</span> : <span className="text-xs text-muted">历史不足</span>}
                      </td>
                    </>
                  ) : (
                    <>
                      <td className="px-2 py-2 text-right font-mono"><div className="text-primary">{percent(st?.ext50_pct)}</div><div className="text-xs text-muted">{fmtRank(st?.ext50_pct_rank)}</div></td>
                      <td className="px-2 py-2 text-right font-mono"><div className="text-primary">{percent(st?.ext200_pct)}</div><div className="text-xs text-muted">{fmtRank(st?.ext200_pct_rank)}</div></td>
                      <td className="px-2 py-2 text-right font-mono"><div className="text-primary">{fmtSigma(st?.sigma_200d)}</div><div className="text-xs text-muted">{fmtRank(st?.sigma_200d_pct_rank)}</div></td>
                      <td className="px-2 py-2 text-right font-mono"><div className="text-primary">{fmtPct(st?.rv20_pct)}</div><div className="text-xs text-muted">{fmtRank(st?.rv20_pct_rank)}</div></td>
                      <td className="px-2 py-2 text-right font-mono text-primary">{ratio(st?.rv20_rv60_ratio)}</td>
                      <td className="px-3 py-2 text-right font-mono text-primary">{percent(st?.rel63_pct)}</td>
                    </>
                  )}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function SmartMoneyDisclosure(p: { cotNote?: string; cotRows?: CotRow[]; cotLoading: boolean; cotError: boolean; flowPanel?: EtfFlowProxyPanel; flowLoading: boolean; flowError: boolean }) {
  const [sub, setSub] = useState<'cot' | 'flow'>('cot')
  const latestCot = p.cotRows?.map((r) => r.as_of).find(Boolean)
  const cotPreview = p.cotError ? 'COT 持仓读取失败' : !p.cotRows?.length ? '暂无 COT 持仓' : p.cotRows.slice(0, 3).map((r) => `${r.symbol} ${r.crowd ?? (r.percentile != null ? '中性' : '—')} ${r.percentile != null ? `${r.percentile.toFixed(0)}%` : '—'}`).join(' · ')
  const flowPreview = p.flowError ? '大单流向读取失败' : p.flowPanel?.rows.length ? p.flowPanel.rows.slice(0, 2).map((r) => `${r.symbol} ${money(r.large_net)}`).join(' · ') : '大单代理·非申赎'

  return (
    <Disclosure
      ariaLabel="聪明钱面板"
      label="聪明钱 · COT 周度 & 大单代理·非申赎"
      summary={`${cotPreview} ｜ ${flowPreview}`}
      badge={
        <div className="flex items-center gap-2">
          {latestCot && <span className="font-mono text-xs text-muted">COT {formatShortDate(latestCot) ?? latestCot}</span>}
          {p.flowPanel && <StatusBadge tone={p.flowPanel.connected ? 'pos' : 'neutral'}>{p.flowPanel.connected ? '长桥已连接' : '未连接'}</StatusBadge>}
        </div>
      }
    >
      <div className="flex flex-col gap-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Segmented ariaLabel="聪明钱子视图" value={sub} options={[{ value: 'cot', label: 'CFTC COT 机构持仓' }, { value: 'flow', label: '大单代理·非申赎' }]} onChange={setSub} size="xs" />
          {sub === 'cot' && <span className="text-xs text-muted">{p.cotNote ?? 'CFTC 官方周度非商业持仓'}</span>}
        </div>
        {sub === 'cot' ? (
          <section aria-label="CFTC COT 机构持仓">
            {p.cotError ? <p className="text-table text-neg">COT 持仓读取失败</p> : p.cotLoading && !p.cotRows ? <p className="text-table text-secondary">正在读取 COT 持仓…</p> : (
              <DataTable columns={COT_COLS} rows={p.cotRows ?? []} getRowKey={(r) => r.symbol} emptyMessage="暂无 COT 持仓数据" stickyHeader={false} className="rounded-md border border-border" />
            )}
          </section>
        ) : (
          <section aria-label="核心 ETF 大单流向代理" className="flex flex-col gap-2.5">
            {p.flowPanel && <p aria-label="流向代理免责声明" className="rounded-md border border-amber-500/30 bg-amber-500/12 px-3 py-2 text-xs text-warn">{p.flowPanel.disclaimer}</p>}
            {p.flowError ? <p className="text-table text-neg">核心 ETF 大单流向读取失败</p> : p.flowLoading && !p.flowPanel ? <p className="text-table text-secondary">正在读取核心 ETF 资金分布…</p> : (
              <DataTable columns={FLOW_COLS} rows={p.flowPanel?.rows ?? []} getRowKey={(r) => r.symbol} emptyMessage="暂无核心 ETF 盘中大单流向快照" stickyHeader={false} className="rounded-md border border-border" />
            )}
          </section>
        )}
      </div>
    </Disclosure>
  )
}
