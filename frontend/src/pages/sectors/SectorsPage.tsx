import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Info } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CotRow,
  type EtfFlowProxyPanel,
  marketQuery,
  type Period,
  sectorQuery,
  type SectorRow,
  type SectorsScreen,
  sectorsQuery,
  type Trail,
  volatilityQuery,
} from '@/api/queries'
import { Disclosure, MethodNote, PageSkeleton, Segmented, SortHeader } from '@/components/Primitives'
import { RrgChart, type RrgScale } from '@/components/RrgChart'
import { Sparkline } from '@/components/Sparkline'
import { changeColor, money, percent, ratio } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { formatShortDate } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { SectorDrawer } from './SectorDrawer'
import { SectorMomentumScatter } from './SectorMomentumScatter'
import { basketShortName, formatBasketTooltip } from './sectorDisplay'
import { QUADRANT_STYLE, strength, TREND_STYLE } from './sectorStyles'
import { StretchScorecard } from './StretchScorecard'

const SORT_KEYS = [
  'rel_1d',
  'rel_1w',
  'median_1w',
  'rel_1m',
  'rel_3m',
  'rel_6m',
  'breadth_ema20_pct',
  'drawdown',
  'rvol_1d',
  'rvol_5d',
  'large_net',
] as const
type SortKey = (typeof SORT_KEYS)[number]

const GROUP_KEYS = ['themes', 'xl', 'styles'] as const
type GroupKey = (typeof GROUP_KEYS)[number]

const DEFAULT_GROUP: GroupKey = 'themes'

const TABS = [
  { value: 'themes', label: '核心赛道' },
  { value: 'xl', label: '标准 11' },
  { value: 'styles', label: '风格' },
] as const

const CLUSTER_KEYS = ['all', 'ai_infra', 'software_frontier', 'consumer_defense', 'cyclical_bio'] as const
type ClusterFilter = (typeof CLUSTER_KEYS)[number]

const CLUSTER_PILLS: readonly { value: ClusterFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'ai_infra', label: 'AI底座' },
  { value: 'software_frontier', label: '软件前沿' },
  { value: 'consumer_defense', label: '消费防御' },
  { value: 'cyclical_bio', label: '周期国防' },
] as const

const RANK_MODE_OPTIONS = [
  { value: 'cw', label: 'Capped-CW' },
  { value: 'median', label: 'Median' },
] as const
type RankModeValue = 'cw' | 'median' | 'other'

const RRG_PERIOD_OPTIONS = [
  { value: 'day', label: '日线' },
  { value: 'week', label: '周线' },
] as const

const RRG_SCALE_OPTIONS = [
  { value: 'balanced', label: '均衡' },
  { value: 'linear', label: '线性' },
] as const

const CHART_VIEW_OPTIONS = [
  { value: 'rrg', label: 'RRG 轮动' },
  { value: 'scatter', label: '1M vs 3M 动量散点' },
] as const

type RightViewMode = 'rrg' | 'scatter' | 'detail'

type TrailPrefs = {
  periodByGroup: Record<GroupKey, 'day' | 'week'>
  weeks: number
  days: number
  scale?: RrgScale
}

const DEFAULT_TRAIL_PREFS: TrailPrefs = {
  periodByGroup: { xl: 'week', themes: 'day', styles: 'day' },
  weeks: 2,
  days: 3,
  scale: 'balanced',
}

function subscribeDesktopXl(cb: () => void): () => void {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return () => {}
  const mq = window.matchMedia('(min-width: 1280px)')
  mq.addEventListener('change', cb)
  return () => mq.removeEventListener('change', cb)
}

function getDesktopXlSnapshot(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return true
  return window.matchMedia('(min-width: 1280px)').matches
}

function useIsDesktopXl(): boolean {
  return useSyncExternalStore(subscribeDesktopXl, getDesktopXlSnapshot, () => true)
}

function signedContracts(value: number | null | undefined): string {
  if (value == null) return '—'
  const rounded = Math.round(value)
  return `${rounded > 0 ? '+' : ''}${rounded.toLocaleString('en-US')}`
}

export function SectorsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const query = useQuery(sectorsQuery)
  const market = useQuery(marketQuery)
  const vol = useQuery(volatilityQuery)
  const isDesktop = useIsDesktopXl()
  const [searchParams, setSearchParams] = useSearchParams()

  const rawGroup = searchParams.get('group')?.trim() ?? null
  const group: GroupKey =
    rawGroup && (GROUP_KEYS as readonly string[]).includes(rawGroup) ? (rawGroup as GroupKey) : DEFAULT_GROUP

  const rawCluster = searchParams.get('cluster')?.trim() ?? null
  const parsedCluster: ClusterFilter =
    rawCluster && (CLUSTER_KEYS as readonly string[]).includes(rawCluster) ? (rawCluster as ClusterFilter) : 'all'

  const rawSymbol = searchParams.get('symbol')
  const rawLegacyEtf = searchParams.get('etf')
  const parsedSymbol = (rawSymbol ?? rawLegacyEtf)?.trim().toUpperCase() || null

  const rawSort = searchParams.get('sort')?.trim() ?? null
  const parsedSort: SortKey =
    rawSort && (SORT_KEYS as readonly string[]).includes(rawSort) ? (rawSort as SortKey) : 'rel_1w'

  const data = query.data

  const symbolOwnerGroup = useMemo(() => {
    if (!data || !parsedSymbol) return null
    const requested = data.groups.find((g) => g.key === group)
    if (requested && requested.rows.some((r) => r.symbol.toUpperCase() === parsedSymbol)) {
      return requested.key as GroupKey
    }
    for (const g of data.groups) {
      if (g.rows.some((r) => r.symbol.toUpperCase() === parsedSymbol)) {
        return g.key as GroupKey
      }
    }
    return null
  }, [data, group, parsedSymbol])

  const selected: string | null = data ? (symbolOwnerGroup ? parsedSymbol : null) : parsedSymbol
  const effectiveGroup: GroupKey = symbolOwnerGroup ?? group
  const selectedThemeCluster = useMemo(() => {
    if (!data || !selected || effectiveGroup !== 'themes') return null
    const themes = data.groups.find((g) => g.key === 'themes')
    return themes?.rows.find((r) => r.symbol.toUpperCase() === selected)?.cluster ?? null
  }, [data, effectiveGroup, selected])
  const effectiveCluster: ClusterFilter =
    effectiveGroup === 'themes'
      ? Boolean(data) && parsedCluster !== 'all' && Boolean(selected) && selectedThemeCluster !== parsedCluster
        ? 'all'
        : parsedCluster
      : 'all'
  const sort: SortKey =
    data && !data.flows_connected && parsedSort === 'large_net'
      ? 'rel_1w'
      : effectiveGroup === 'styles' && (parsedSort === 'median_1w' || parsedSort === 'breadth_ema20_pct')
        ? 'rel_1w'
        : parsedSort

  const [detailPeriod, setDetailPeriod] = useLocalStorageState<Period>('tb.sectors.detailPeriod', 'day')
  const [trailPrefs, setTrailPrefs] = useLocalStorageState<TrailPrefs>('tb.sectors.trail', DEFAULT_TRAIL_PREFS)
  const [hovered, setHovered] = useState<string | null>(null)
  const [idleChartMode, setIdleChartMode] = useState<'rrg' | 'scatter'>('rrg')
  // Scope right-pane view override to the active symbol so external switches open detail automatically.
  const [overrideForSymbol, setOverrideForSymbol] = useState<{ symbol: string; view: 'rrg' | 'scatter' } | null>(null)
  const rightTab: RightViewMode = selected
    ? overrideForSymbol && overrideForSymbol.symbol === selected
      ? overrideForSymbol.view
      : 'detail'
    : idleChartMode

  const patchParams = useCallback(
    (
      patch: { group?: GroupKey; cluster?: ClusterFilter; symbol?: string | null; sort?: SortKey },
      replace = true,
    ) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('etf')
          if (patch.group !== undefined) {
            if (patch.group === DEFAULT_GROUP) next.delete('group')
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
        { replace },
      )
    },
    [setSearchParams],
  )

  useEffect(() => {
    const desired = new URLSearchParams(searchParams)
    desired.delete('etf')
    if (effectiveGroup === DEFAULT_GROUP) {
      if (searchParams.get('group') !== DEFAULT_GROUP) {
        desired.delete('group')
      }
    } else {
      desired.set('group', effectiveGroup)
    }
    if (effectiveCluster === 'all') desired.delete('cluster')
    else desired.set('cluster', effectiveCluster)
    if (!selected) desired.delete('symbol')
    else desired.set('symbol', selected)
    if (sort === 'rel_1w') desired.delete('sort')
    else desired.set('sort', sort)

    if (desired.toString() !== searchParams.toString()) {
      setSearchParams(desired, { replace: true })
    }
  }, [effectiveCluster, effectiveGroup, searchParams, selected, setSearchParams, sort])

  const selectSymbol = useCallback(
    (sym: string | null) => {
      patchParams({ symbol: sym }, true)
      if (sym) {
        setOverrideForSymbol(null)
      } else {
        setHovered(null)
      }
    },
    [patchParams],
  )

  useEscHandler(
    ESC_PRIORITY.INSPECTOR,
    isDesktop && Boolean(selected) && rightTab !== 'detail',
    () => selectSymbol(null),
  )

  const changeGroup = useCallback(
    (next: GroupKey) => {
      const clearSelection = Boolean(selected && symbolOwnerGroup !== next)
      patchParams(
        clearSelection ? { group: next, cluster: 'all', symbol: null } : { group: next, cluster: 'all' },
        true,
      )
      if (clearSelection) {
        setOverrideForSymbol(null)
        setHovered(null)
      }
    },
    [patchParams, selected, symbolOwnerGroup],
  )

  const clusterCounts = useMemo(() => {
    const counts: Record<ClusterFilter, number> = {
      all: 0,
      ai_infra: 0,
      software_frontier: 0,
      consumer_defense: 0,
      cyclical_bio: 0,
    }
    const themes = data?.groups.find((g) => g.key === 'themes')
    if (!themes) return counts
    counts.all = themes.rows.length
    for (const r of themes.rows) {
      if (r.cluster && r.cluster in counts) {
        counts[r.cluster as ClusterFilter] += 1
      }
    }
    return counts
  }, [data])

  const activeGroup = useMemo(() => {
    if (!data) return null
    const found = data.groups.find((g) => g.key === effectiveGroup)
    if (!found) return null
    const filteredRows =
      effectiveGroup === 'themes' && effectiveCluster !== 'all'
        ? found.rows.filter((r) => r.cluster === effectiveCluster)
        : found.rows
    return {
      ...found,
      totalCount: found.rows.length,
      rows: [...filteredRows].sort((a, b) => {
        const av = a[sort]
        const bv = b[sort]
        if (av == null && bv == null) return 0
        if (av == null) return 1
        if (bv == null) return -1
        return bv - av
      }),
    }
  }, [data, effectiveCluster, effectiveGroup, sort])

  const changeCluster = useCallback(
    (next: ClusterFilter) => {
      const themes = data?.groups.find((g) => g.key === 'themes')
      const keepSelected =
        !selected ||
        next === 'all' ||
        Boolean(themes?.rows.some((r) => r.symbol.toUpperCase() === selected && r.cluster === next))
      patchParams(keepSelected ? { cluster: next } : { cluster: next, symbol: null }, true)
      if (!keepSelected) {
        setOverrideForSymbol(null)
        setHovered(null)
      }
    },
    [data, patchParams, selected],
  )

  const rowKeys = useMemo(() => (activeGroup ? activeGroup.rows.map((r) => r.symbol) : []), [activeGroup])

  const { cursorKey, rowRef, scrollRow } = useRowCursor({
    keys: rowKeys,
    selected,
    onSelect: (sym) => selectSymbol(sym),
    enabled: Boolean(data),
  })

  useEffect(() => {
    if (selected && rowKeys.includes(selected)) {
      scrollRow(selected)
    }
  }, [rowKeys, scrollRow, selected])

  if (query.isPending) return <PageSkeleton variant="sectors" />
  if (query.isError || !data) {
    return (
      <section
        aria-label="板块读取异常"
        className="rounded-lg border border-dashed border-border bg-surface p-4 text-xs text-rose-300"
      >
        {query.error?.message ?? '板块页读取失败'}
      </section>
    )
  }

  const period = trailPrefs.periodByGroup[effectiveGroup] ?? (effectiveGroup === 'xl' ? 'week' : 'day')
  const length = period === 'week' ? trailPrefs.weeks : trailPrefs.days
  const rrgScale: RrgScale = trailPrefs.scale === 'linear' ? 'linear' : 'balanced'
  const setPeriod = (next: 'day' | 'week') =>
    setTrailPrefs((prev) => ({
      ...prev,
      periodByGroup: { ...prev.periodByGroup, [effectiveGroup]: next },
    }))
  const setLength = (next: number) =>
    setTrailPrefs((prev) => (period === 'week' ? { ...prev, weeks: next } : { ...prev, days: next }))
  const setRrgScale = (next: RrgScale) => setTrailPrefs((prev) => ({ ...prev, scale: next }))

  const visibleSet = new Set(rowKeys)
  const trails = data.trails.filter(
    (t) =>
      t.group === effectiveGroup &&
      t.period === period &&
      (effectiveGroup !== 'themes' || effectiveCluster === 'all' || visibleSet.has(t.symbol)),
  )
  const trailBySymbol = new Map<string, Trail>(trails.map((t) => [t.symbol.toUpperCase(), t]))
  const showDockedDetail = isDesktop && Boolean(selected) && rightTab === 'detail'
  const showOverlayDetail = !isDesktop && Boolean(selected)
  const pw = data.pullback_window

  const Heading = embedded ? 'h2' : 'h1'
  const content = (
    <div className={cn('flex flex-col gap-2.5', !embedded && 'mx-auto max-w-[1440px] p-3')}>
      <section
        aria-label="顶部"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-1.5"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="text-sm font-semibold text-foreground">聪明钱与板块</Heading>
          <MethodNote label="口径" title="板块强弱、核心赛道 v2 与 RRG 规则">
            <div className="space-y-1.5">
              <p>
                截至 {data.as_of ?? '—'} · RRG {data.rrg_version} · 分层 {data.tier_version} · 篮子{' '}
                {data.basket_version} · 回调 {data.resilience_version}。
              </p>
              <p>
                相对强弱 = ETF/Capped-CW 篮子区间涨跌幅 − SPY 区间涨跌幅（百分点）；中位1周 = 成分股横截面 1W 相对 SPY 中位数，支持一键切换对比。
              </p>
              <p>
                🔥 情绪警报仅在非情绪主导板块内、情绪股正向贡献占比 &gt; 50% 且当周涨幅通过 52 周历史波动率显著性门禁时点亮，严禁将局部妖股暴涨当作机构主线追高。
              </p>
              <p>大单净额按单笔大小估算，属于盘中大单代理，不代表真实机构身份或一级市场申赎净流入；自定义篮子覆盖率 &lt; 70% 时保守置空并标出覆盖比例。</p>
              {data.tier_benchmark_warning && <p>{data.tier_benchmark_warning}</p>}
            </div>
          </MethodNote>
          <Segmented ariaLabel="板块组" value={effectiveGroup} options={TABS} onChange={changeGroup} size="xs" />
          {pw?.active && (
            <span
              aria-label="大盘回调窗口状态"
              title={`SPX 回调窗口：${pw.t_high ?? '—'} → ${pw.t_low ?? '—'} · ATR% ${pw.spx_atr_pct ?? '—'}% · 距顶 ${pw.sessions_since_high ?? '—'} 交易日`}
              className={cn(
                'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums',
                pw.phase === 'rebound'
                  ? 'border-sky-500/28 bg-sky-500/14 text-sky-300'
                  : 'border-amber-500/28 bg-amber-500/14 text-amber-300',
              )}
            >
              <span>SPX 回调·{pw.phase === 'rebound' ? '反弹期' : '下跌期'}</span>
              <span>
                {percent(pw.spx_drawdown_pct)}
                {pw.phase === 'rebound' && pw.spx_rebound_pct != null ? ` / ${percent(pw.spx_rebound_pct)}` : ''}
              </span>
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground">RRG</span>
            <Segmented ariaLabel="四象限周期" value={period} options={RRG_PERIOD_OPTIONS} onChange={setPeriod} size="xs" />
            <Segmented ariaLabel="RRG坐标" value={rrgScale} options={RRG_SCALE_OPTIONS} onChange={setRrgScale} size="xs" />
          </div>
          <label className="flex items-center gap-1.5 text-muted-foreground tabular-nums">
            <span>
              轨迹 {length} {period === 'week' ? '周' : '日'}
            </span>
            <input
              type="range"
              aria-label="轨迹长度"
              className="w-20 accent-sky-400"
              min={period === 'week' ? 2 : 3}
              max={period === 'week' ? 8 : 20}
              value={length}
              onChange={(e) => setLength(Number(e.target.value))}
            />
          </label>
        </div>
      </section>

      <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,62fr)_minmax(0,38fr)]">
        <Ranking
          data={data}
          effectiveGroup={effectiveGroup}
          cluster={effectiveCluster}
          clusterCounts={clusterCounts}
          onClusterChange={changeCluster}
          activeGroup={activeGroup}
          rrgPeriod={period}
          trailBySymbol={trailBySymbol}
          sort={sort}
          onSort={(k) => patchParams({ sort: k }, true)}
          selected={selected}
          cursorKey={cursorKey}
          hovered={hovered}
          detailPeriod={detailPeriod}
          rowRef={rowRef}
          onHover={setHovered}
          onSelect={(sym) => selectSymbol(sym)}
        />

        <div className="flex flex-col gap-2 xl:sticky xl:top-3">
          {isDesktop && selected ? (
            <div className="flex items-center justify-between gap-2">
              <Segmented<RightViewMode>
                ariaLabel="右栏视图"
                value={rightTab}
                options={[
                  { value: 'rrg', label: 'RRG' },
                  { value: 'scatter', label: '动量散点' },
                  { value: 'detail', label: `详情 · ${basketShortName(selected) ?? selected}` },
                ]}
                onChange={(next) => {
                  if (next === 'detail') {
                    setOverrideForSymbol(null)
                  } else {
                    setOverrideForSymbol({ symbol: selected, view: next })
                    setIdleChartMode(next)
                  }
                }}
                size="xs"
              />
              <span className="text-[11px] text-muted-foreground">↑/↓ 切换 · Esc 返回</span>
            </div>
          ) : (
            <div className="flex items-center justify-between gap-2">
              <Segmented<'rrg' | 'scatter'>
                ariaLabel="轮动图表切换"
                value={idleChartMode}
                options={CHART_VIEW_OPTIONS}
                onChange={setIdleChartMode}
                size="xs"
              />
              <span className="text-[11px] text-muted-foreground">悬停联动 · 点击开详情</span>
            </div>
          )}

          {showDockedDetail && selected ? (
            <SectorDrawer
              symbol={selected}
              period={detailPeriod}
              onPeriodChange={setDetailPeriod}
              variant="docked"
              onClose={() => selectSymbol(null)}
            />
          ) : rightTab === 'scatter' ? (
            <section aria-label="板块动量散点" className="rounded-lg border border-border bg-surface p-2.5">
              <SectorMomentumScatter
                rows={activeGroup?.rows ?? []}
                hovered={hovered}
                selected={selected}
                onHover={setHovered}
                onSelect={(sym) => selectSymbol(sym)}
              />
              <p className="mt-1.5 flex items-center justify-between text-[11px] text-muted-foreground">
                <span>
                  {TABS.find((t) => t.value === effectiveGroup)?.label} · X=3M 相对强弱 / Y=1M 相对强弱 · 气泡=5d 量比
                </span>
                <span>点击开详情 · Shift+点击开速览</span>
              </p>
            </section>
          ) : (
            <section aria-label="RRG 轮动" className="rounded-lg border border-border bg-surface p-2.5">
              <RrgChart
                trails={trails}
                count={length}
                scale={rrgScale}
                hovered={hovered}
                selected={selected}
                onHover={setHovered}
                onSelect={(sym) => selectSymbol(sym)}
              />
              <p className="mt-1 flex items-center justify-between text-[11px] text-muted-foreground">
                <span>
                  {TABS.find((t) => t.value === effectiveGroup)?.label} · {period === 'week' ? '周线' : '日线'}（基准 SPY · {data.rrg_version} · {rrgScale === 'balanced' ? '均衡坐标' : '线性坐标'}）
                </span>
                <span>悬停联动 · 点击打开详情</span>
              </p>
            </section>
          )}
        </div>
      </div>

      <StretchScorecard
        data={data}
        groupKey={effectiveGroup}
        clusterFilter={effectiveGroup === 'themes' ? effectiveCluster : 'all'}
        selected={selected}
        hovered={hovered}
        onHover={setHovered}
        onSelect={(sym) => selectSymbol(sym)}
      />

      <section aria-label="聪明钱面板" className="flex flex-col gap-1.5">
        <SummaryDisclosure data={data} />
        <CotDisclosure
          note={market.data?.positioning.note}
          rows={market.data?.positioning.rows}
          loading={market.isPending}
          error={market.isError}
        />
        <FlowDisclosure panel={vol.data?.etf_flow_proxy} loading={vol.isPending} error={vol.isError} />
      </section>
    </div>
  )

  const overlay =
    showOverlayDetail && selected ? (
      <SectorDrawer
        symbol={selected}
        period={detailPeriod}
        onPeriodChange={setDetailPeriod}
        variant="overlay"
        onClose={() => selectSymbol(null)}
      />
    ) : null

  if (embedded) {
    return (
      <>
        {content}
        {overlay}
      </>
    )
  }

  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-canvas">
      {content}
      {overlay}
    </main>
  )
}

function Ranking({
  data,
  effectiveGroup,
  cluster,
  clusterCounts,
  onClusterChange,
  activeGroup,
  rrgPeriod,
  trailBySymbol,
  sort,
  onSort,
  selected,
  cursorKey,
  hovered,
  detailPeriod,
  rowRef,
  onHover,
  onSelect,
}: {
  data: SectorsScreen
  effectiveGroup: GroupKey
  cluster: ClusterFilter
  clusterCounts: Record<ClusterFilter, number>
  onClusterChange: (c: ClusterFilter) => void
  activeGroup: (SectorsScreen['groups'][number] & { rows: SectorRow[]; totalCount: number }) | null
  rrgPeriod: 'day' | 'week'
  trailBySymbol: Map<string, Trail>
  sort: SortKey
  onSort: (k: SortKey) => void
  selected: string | null
  cursorKey: string | null
  hovered: string | null
  detailPeriod: Period
  rowRef: (key: string) => (el: HTMLElement | null) => void
  onHover: (symbol: string | null) => void
  onSelect: (s: string) => void
}) {
  const queryClient = useQueryClient()
  const showFlowCol = data.flows_connected
  const showDiagCols = effectiveGroup !== 'styles'
  const colCount = 10 + (showDiagCols ? 2 : 0) + (showFlowCol ? 1 : 0)
  const rankMode: RankModeValue = sort === 'median_1w' ? 'median' : sort === 'rel_1w' ? 'cw' : 'other'

  return (
    <section aria-label="强弱排名" className="overflow-x-auto rounded-lg border border-border bg-surface">
      {effectiveGroup === 'themes' && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset px-2.5 py-1.5">
          <div role="group" aria-label="赛道集群筛选" className="flex flex-wrap items-center gap-1">
            {CLUSTER_PILLS.map((pill) => {
              const active = cluster === pill.value
              const count = clusterCounts[pill.value]
              return (
                <button
                  key={pill.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onClusterChange(pill.value)}
                  className={cn(
                    'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition-colors whitespace-nowrap',
                    active
                      ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                      : 'border-border bg-surface text-muted-foreground hover:border-border-strong hover:text-foreground',
                  )}
                >
                  <span>{pill.label}</span>
                  {count > 0 && (
                    <span className={cn('font-mono text-[10px] tabular-nums', active ? 'text-sky-200/80' : 'text-slate-400')}>
                      {count}
                    </span>
                  )}
                </button>
              )
            })}
          </div>
          <div className="flex items-center gap-1.5">
            <span className="text-[11px] text-muted-foreground">排序</span>
            <Segmented<RankModeValue>
              ariaLabel="排序口径"
              value={rankMode}
              options={RANK_MODE_OPTIONS}
              onChange={(next) => onSort(next === 'median' ? 'median_1w' : 'rel_1w')}
              size="xs"
            />
          </div>
        </div>
      )}
      <table className="w-full text-xs tabular-nums" aria-activedescendant={cursorKey ? `sector-row-${cursorKey}` : undefined}>
        <thead className="sticky top-0 z-10 bg-inset text-[11px] text-muted-foreground">
          <tr className="border-b border-border">
            <th className="px-1.5 py-1.5 text-left font-normal">板块</th>
            <th className="px-[3px] py-1.5 text-right font-normal">
              <SortHeader label="1日" active={sort === 'rel_1d'} onClick={() => onSort('rel_1d')} />
            </th>
            <th className="px-[3px] py-1.5 text-right font-normal">
              <SortHeader label="1周" active={sort === 'rel_1w'} onClick={() => onSort('rel_1w')} />
            </th>
            {showDiagCols && (
              <th className="px-[3px] py-1.5 text-right font-normal">
                <SortHeader label="中位1周" active={sort === 'median_1w'} onClick={() => onSort('median_1w')} />
              </th>
            )}
            <th className="px-[3px] py-1.5 text-right font-normal">
              <SortHeader label="1月" active={sort === 'rel_1m'} onClick={() => onSort('rel_1m')} />
            </th>
            <th className="px-[3px] py-1.5 text-right font-normal">
              <SortHeader label="3月" active={sort === 'rel_3m'} onClick={() => onSort('rel_3m')} />
            </th>
            <th className="px-[3px] py-1.5 text-right font-normal">
              <SortHeader label="6月" active={sort === 'rel_6m'} onClick={() => onSort('rel_6m')} />
            </th>
            {showDiagCols && (
              <th className="px-[3px] py-1.5 text-right font-normal">
                <SortHeader label="广度" active={sort === 'breadth_ema20_pct'} onClick={() => onSort('breadth_ema20_pct')} />
              </th>
            )}
            <th className="px-[3px] py-1.5 text-right font-normal">
              <SortHeader label="距52周高" active={sort === 'drawdown'} onClick={() => onSort('drawdown')} />
            </th>
            <th className="px-[3px] py-1.5 text-right font-normal whitespace-nowrap">
              <span className="inline-flex items-center gap-0.5">
                <SortHeader label="量比1d" active={sort === 'rvol_1d'} onClick={() => onSort('rvol_1d')} />
                <span aria-hidden="true">/</span>
                <SortHeader label="5d" active={sort === 'rvol_5d'} onClick={() => onSort('rvol_5d')} />
              </span>
            </th>
            {showFlowCol && (
              <th className="px-[3px] py-1.5 text-right font-normal">
                <SortHeader label="大单净额" active={sort === 'large_net'} onClick={() => onSort('large_net')} />
              </th>
            )}
            <th className="px-[3px] py-1.5 text-left font-normal">趋势</th>
            <th className="px-1 py-1.5 text-left font-normal whitespace-nowrap">
              RRG ({rrgPeriod === 'week' ? '周线' : '日线'})
            </th>
          </tr>
        </thead>
        {activeGroup && (
          <tbody>
            <tr className="border-b border-border bg-inset/70">
              <td colSpan={colCount} className="px-2 py-1 text-[11px] font-medium text-muted-foreground">
                {activeGroup.title}
                {effectiveGroup === 'themes' && cluster !== 'all'
                  ? ` · ${CLUSTER_PILLS.find((p) => p.value === cluster)?.label ?? cluster}（${activeGroup.rows.length} / 共 ${activeGroup.totalCount}）`
                  : ` · 已计算 ${activeGroup.computed} / 共 ${activeGroup.rows.length}`}
              </td>
            </tr>
            {activeGroup.rows.map((row: SectorRow) => {
              const isSelected = selected === row.symbol
              const isCursor = cursorKey === row.symbol && !isSelected
              const isHovered = hovered === row.symbol
              const medianTooltipParts = [
                row.median_1m != null ? `中位1M ${percent(row.median_1m)}` : null,
                row.median_3m != null ? `中位3M ${percent(row.median_3m)}` : null,
                row.skew_gap_1w != null ? `偏度差 ${percent(row.skew_gap_1w)}` : null,
                row.spec_spread_1w != null ? `情绪-非情绪利差 ${percent(row.spec_spread_1w)}` : null,
              ].filter(Boolean)
              const breadthTooltipParts = [
                row.breadth_ema20_pct != null ? `EMA20 ${Math.round(row.breadth_ema20_pct)}%` : null,
                row.breadth_sma50_pct != null ? `SMA50 ${Math.round(row.breadth_sma50_pct)}%` : null,
                row.leader_count != null && row.spec_count != null
                  ? `机构龙头 ${row.leader_count} · 情绪股 ${row.spec_count}`
                  : null,
                row.hype_share_1w != null ? `情绪正向贡献 ${(row.hype_share_1w * 100).toFixed(0)}%` : null,
              ].filter(Boolean)
              const flowTooltipParts = [
                row.flow_coverage ? `大单覆盖 ${row.flow_coverage}` : null,
                row.large_net == null && row.flow_coverage ? '覆盖率 < 70% 保守置空' : null,
                row.large_net_5d != null ? `5 日累计 ${money(row.large_net_5d)}` : null,
              ].filter(Boolean)
              return (
                <tr
                  key={row.symbol}
                  id={`sector-row-${row.symbol}`}
                  data-symbol={row.symbol}
                  ref={rowRef(row.symbol)}
                  aria-selected={isSelected}
                  onClick={() => onSelect(row.symbol)}
                  onMouseEnter={() => {
                    onHover(row.symbol)
                    void queryClient.prefetchQuery(sectorQuery(row.symbol, detailPeriod))
                  }}
                  onMouseLeave={() => onHover(null)}
                  className={cn(
                    'h-7 cursor-pointer border-b border-border last:border-0 transition-colors',
                    isSelected
                      ? 'bg-hover ring-1 ring-inset ring-sky-400/40'
                      : isHovered
                        ? 'bg-hover/75'
                        : isCursor
                          ? 'bg-elevated ring-1 ring-inset ring-border-strong'
                          : 'hover:bg-hover/50',
                  )}
                >
                  <td className="px-1.5 py-1 whitespace-nowrap">
                    <span className="inline-flex items-center gap-1">
                      {(() => {
                        const shortName = basketShortName(row.symbol)
                        if (shortName) {
                          return (
                            <span
                              className="font-medium text-foreground"
                              title={formatBasketTooltip(row.symbol, row.label)}
                            >
                              {shortName}
                            </span>
                          )
                        }
                        return (
                          <>
                            <span className="font-mono font-medium text-foreground">{row.symbol}</span>
                            <span className="text-muted-foreground">{row.label}</span>
                          </>
                        )
                      })()}
                      {row.is_local_hype && (
                        <span
                          aria-label="局部情绪警报"
                          title={`局部情绪炒作警报：情绪股贡献 ${row.hype_share_1w != null ? `${(row.hype_share_1w * 100).toFixed(0)}%` : '—'}${row.spec_spread_1w != null ? ` · 利差 ${percent(row.spec_spread_1w)}` : ''}`}
                          className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[10px] font-medium text-amber-300"
                        >
                          🔥情绪
                        </span>
                      )}
                      {row.weighting_mode === 'equal_weight_fallback' && (
                        <span
                          title="当前篮子因市值覆盖历史不足，整段回退等权基准（非 Capped-CW）"
                          className="rounded border border-border bg-elevated px-1 py-0 font-mono text-[10px] text-slate-400"
                        >
                          EW
                        </span>
                      )}
                      {row.gap && (
                        <span
                          title={row.gap}
                          aria-label={`数据缺口：${row.gap}`}
                          className="inline-flex text-slate-400 hover:text-foreground"
                        >
                          <Info className="h-3 w-3" aria-hidden="true" />
                        </span>
                      )}
                    </span>
                  </td>
                  <td className="px-[3px] py-1 text-right font-mono" style={strength(row.rel_1d)}>
                    {percent(row.rel_1d)}
                  </td>
                  <td className="px-[3px] py-1 text-right font-mono" style={strength(row.rel_1w)}>
                    {percent(row.rel_1w)}
                  </td>
                  {showDiagCols && (
                    <td
                      className="px-[3px] py-1 text-right font-mono"
                      style={strength(row.median_1w)}
                      title={medianTooltipParts.length > 0 ? medianTooltipParts.join(' · ') : undefined}
                    >
                      {percent(row.median_1w)}
                    </td>
                  )}
                  {(['rel_1m', 'rel_3m', 'rel_6m'] as const).map((k) => (
                    <td key={k} className="px-[3px] py-1 text-right font-mono" style={strength(row[k])}>
                      {percent(row[k])}
                    </td>
                  ))}
                  {showDiagCols && (
                    <td
                      className="px-[3px] py-1 text-right font-mono text-muted-foreground"
                      title={breadthTooltipParts.length > 0 ? breadthTooltipParts.join(' · ') : undefined}
                    >
                      {row.breadth_ema20_pct != null ? (
                        <span className={cn(row.breadth_ema20_pct >= 50 ? 'text-foreground' : 'text-muted-foreground')}>
                          {Math.round(row.breadth_ema20_pct)}%
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                  )}
                  <td className="px-[3px] py-1 text-right font-mono">{percent(row.drawdown)}</td>
                  <td className="px-[3px] py-1 text-right font-mono whitespace-nowrap text-muted-foreground">
                    <span className="text-foreground">{ratio(row.rvol_1d)}</span>
                    <span className="mx-0.5 text-slate-600">/</span>
                    <span>{ratio(row.rvol_5d)}</span>
                  </td>
                  {showFlowCol && (
                    <td
                      className="px-[3px] py-1 text-right font-mono whitespace-nowrap"
                      title={flowTooltipParts.length > 0 ? flowTooltipParts.join(' · ') : undefined}
                    >
                      {row.large_net != null ? (
                        money(row.large_net)
                      ) : row.flow_coverage ? (
                        <span className="text-[10px] text-slate-400">{row.flow_coverage}</span>
                      ) : (
                        ''
                      )}
                    </td>
                  )}
                  <td className={cn('px-[3px] py-1 whitespace-nowrap', TREND_STYLE[row.trend])}>{row.trend}</td>
                  <td className="px-1 py-1 whitespace-nowrap">
                    {(() => {
                      const activeQuadrant = trailBySymbol.get(row.symbol.toUpperCase())?.quadrant ?? row.quadrant
                      return activeQuadrant ? (
                        <span className={cn('rounded px-1.5 py-0.5 text-[11px]', QUADRANT_STYLE[activeQuadrant])}>
                          {activeQuadrant}
                        </span>
                      ) : (
                        <span className="text-[11px] text-muted-foreground">历史不足</span>
                      )
                    })()}
                  </td>
                </tr>
              )
            })}
          </tbody>
        )}
      </table>
    </section>
  )
}

function SummaryDisclosure({ data }: { data: SectorsScreen }) {
  const summaryText = data.summary
    .map((c) => {
      const ma = c.above_ma50 == null ? '' : c.above_ma50 ? ' ▲50日' : ' ▼50日'
      return `${c.label} ${percent(c.change_1w)}${ma}`
    })
    .join(' · ')

  return (
    <Disclosure ariaLabel="风险偏好与市场结构" label="风险偏好" summary={summaryText || '暂无数据'}>
      <div className="grid grid-cols-2 gap-2 p-2.5 lg:grid-cols-4">
        {data.summary.map((card) => (
          <article key={card.key} aria-label={card.label} className="rounded-md border border-border bg-inset p-2.5">
            <div className="flex items-start justify-between gap-2">
              <span className="text-xs text-muted-foreground">{card.label}</span>
              {card.above_ma50 != null && (
                <span className={cn('text-xs', card.above_ma50 ? 'text-pos' : 'text-neg')}>
                  {card.above_ma50 ? '在 50 日线上' : '在 50 日线下'}
                </span>
              )}
            </div>
            <div className="mt-0.5 flex items-end justify-between gap-2">
              <span className="font-mono text-base font-semibold text-foreground tabular-nums">
                {percent(card.change_1w)}
                <span className="ml-1 font-sans text-xs font-normal text-muted-foreground">近一周</span>
              </span>
              <Sparkline values={card.sparkline} width={84} height={24} className="text-slate-400" />
            </div>
            <p className="mt-1 text-[11px] leading-snug text-muted-foreground">{card.note}</p>
          </article>
        ))}
      </div>
    </Disclosure>
  )
}

function CotDisclosure({
  note,
  rows,
  loading,
  error,
}: {
  note: string | undefined
  rows: CotRow[] | undefined
  loading: boolean
  error: boolean
}) {
  const latestDate = rows?.map((r) => r.as_of).find((d): d is string => Boolean(d))
  const summary = error ? (
    <span className="text-rose-300">COT 持仓读取失败</span>
  ) : loading && !rows ? (
    '正在读取 COT 持仓…'
  ) : !rows || rows.length === 0 ? (
    '暂无 COT 持仓数据'
  ) : (
    rows
      .map((r) => {
        const pct = r.percentile == null ? '—' : `${r.percentile.toFixed(0)}%`
        const tag = r.crowd ? ` ${r.crowd}` : r.percentile != null ? ' 中性' : ''
        return `${r.symbol}${tag} ${pct}`
      })
      .join(' · ')
  )

  return (
    <Disclosure
      ariaLabel="CFTC COT 机构持仓"
      label="COT 周度"
      summary={summary}
      badge={latestDate ? <span className="font-mono text-[11px] text-muted-foreground tabular-nums">截至 {formatShortDate(latestDate) ?? latestDate}</span> : undefined}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border bg-inset px-3 py-1.5">
        <span className="text-xs font-medium text-foreground">CFTC COT 机构持仓分位</span>
        <span className="text-[11px] text-muted-foreground">{note ?? 'CFTC 官方周度非商业持仓'}</span>
      </div>
      {error ? (
        <p className="p-3 text-xs text-rose-300">COT 持仓读取失败</p>
      ) : loading && !rows ? (
        <p className="p-3 text-xs text-muted-foreground">正在读取 COT 持仓…</p>
      ) : !rows || rows.length === 0 ? (
        <p className="p-3 text-xs text-muted-foreground">暂无 COT 持仓数据</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead className="bg-inset text-[11px] text-muted-foreground">
              <tr className="border-b border-border">
                <th className="px-3 py-1.5 text-left font-normal">合约</th>
                <th className="px-2 py-1.5 text-right font-normal">非商业净头寸</th>
                <th className="px-2 py-1.5 text-left font-normal">3 年分位</th>
                <th className="px-2 py-1.5 text-left font-normal">拥挤度</th>
                <th className="px-3 py-1.5 text-right font-normal">截至</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.symbol} className="border-b border-border last:border-0 hover:bg-hover/60">
                  <td className="px-3 py-1.5">
                    <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-xs font-medium text-foreground">
                      {r.symbol}
                    </span>
                    <span className="ml-2 text-xs text-slate-300">{r.label}</span>
                  </td>
                  <td className={cn('px-2 py-1.5 text-right font-mono text-xs', changeColor(r.net))}>
                    {signedContracts(r.net)}
                  </td>
                  <td className="px-2 py-1.5">
                    <div className="flex items-center gap-2">
                      <div className="h-1.5 w-20 overflow-hidden rounded-full bg-elevated">
                        <div
                          className={cn(
                            'h-full rounded-full',
                            r.percentile == null
                              ? 'bg-slate-600'
                              : r.crowd === '空头拥挤'
                                ? 'bg-rose-400'
                                : r.crowd === '多头拥挤'
                                  ? 'bg-amber-400'
                                  : 'bg-sky-400',
                          )}
                          style={{ width: `${r.percentile == null ? 0 : Math.min(100, Math.max(0, r.percentile))}%` }}
                        />
                      </div>
                      <span className="font-mono text-xs text-muted-foreground">
                        {r.percentile == null ? '—' : `${r.percentile.toFixed(0)}%`}
                      </span>
                    </div>
                  </td>
                  <td className="px-2 py-1.5 text-xs whitespace-nowrap">
                    {r.crowd ? (
                      <span
                        className={cn(
                          'rounded border px-1.5 py-0.5 font-medium',
                          r.crowd === '空头拥挤'
                            ? 'border-rose-500/28 bg-rose-500/14 text-rose-300'
                            : 'border-amber-500/28 bg-amber-500/14 text-amber-300',
                        )}
                      >
                        {r.crowd}
                      </span>
                    ) : r.percentile != null ? (
                      <span className="text-muted-foreground">中性</span>
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-xs text-muted-foreground whitespace-nowrap">
                    {r.as_of ?? '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Disclosure>
  )
}

function FlowDisclosure({
  panel,
  loading,
  error,
}: {
  panel: EtfFlowProxyPanel | undefined
  loading: boolean
  error: boolean
}) {
  const summary = error ? (
    <span className="text-rose-300">核心 ETF 大单流向读取失败</span>
  ) : loading && !panel ? (
    '正在读取核心 ETF 资金分布…'
  ) : !panel || panel.rows.length === 0 ? (
    '暂无核心 ETF 盘中大单流向快照'
  ) : (
    panel.rows.map((r) => `${r.symbol} ${money(r.large_net)}`).join(' · ')
  )

  const badge = panel ? (
    <span
      className={cn(
        'rounded border px-1.5 py-0.5 text-[11px] font-medium',
        panel.connected
          ? 'border-emerald-500/25 bg-emerald-500/12 text-emerald-300'
          : 'border-border bg-elevated text-muted-foreground',
      )}
    >
      {panel.connected ? '长桥已连接' : '未连接'}
    </span>
  ) : undefined

  return (
    <Disclosure ariaLabel="核心 ETF 大单流向代理" label="大单代理·非申赎" summary={summary} badge={badge}>
      {panel && (
        <p
          aria-label="流向代理免责声明"
          className="border-b border-amber-500/25 bg-amber-500/10 px-3 py-1.5 text-[11px] leading-snug text-amber-300"
        >
          {panel.disclaimer}
        </p>
      )}
      {error ? (
        <p className="p-3 text-xs text-rose-300">核心 ETF 大单流向读取失败</p>
      ) : loading && !panel ? (
        <p className="p-3 text-xs text-muted-foreground">正在读取核心 ETF 资金分布…</p>
      ) : !panel || panel.rows.length === 0 ? (
        <p className="p-3 text-xs text-muted-foreground">暂无核心 ETF 盘中大单流向快照</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead className="bg-inset text-[11px] text-muted-foreground">
              <tr className="border-b border-border">
                <th className="px-3 py-1.5 text-left font-normal">ETF</th>
                <th className="px-2 py-1.5 text-right font-normal">当日大单净额</th>
                <th className="px-2 py-1.5 text-right font-normal">5日累计</th>
                <th className="px-2 py-1.5 text-right font-normal">大单占比</th>
                <th className="px-3 py-1.5 text-right font-normal">截至</th>
              </tr>
            </thead>
            <tbody>
              {panel.rows.map((r) => (
                <tr key={r.symbol} className="border-b border-border last:border-0 hover:bg-hover/60">
                  <td className="px-3 py-1.5">
                    <span className="font-mono font-medium text-foreground">{r.symbol}</span>
                    <span className="ml-2 text-xs text-muted-foreground">{r.label}</span>
                  </td>
                  <td className={cn('px-2 py-1.5 text-right font-mono text-xs font-medium', changeColor(r.large_net))}>
                    {money(r.large_net)}
                  </td>
                  <td className={cn('px-2 py-1.5 text-right font-mono text-xs', changeColor(r.large_net_5d))}>
                    {money(r.large_net_5d)}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-xs text-muted-foreground">
                    {r.large_share_pct == null ? '—' : `${r.large_share_pct.toFixed(1)}%`}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-xs text-muted-foreground whitespace-nowrap">
                    {r.as_of ?? '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Disclosure>
  )
}
