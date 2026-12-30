import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronRight, Info } from 'lucide-react'
import { type CSSProperties, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import {
  type CotRow,
  marketQuery,
  type Period,
  rotationPullbacksQuery,
  sectorQuery,
  type SectorRow,
  sectorsQuery,
  type SectorsScreenWithP3,
} from '@/api/queries'
import { useReportAiContext } from '@/components/AiWorkspaceContext'
import { DraggableContextBlock } from '@/components/ModuleCard'
import {
  DataTable,
  type DataTableColumn,
  MethodologyPopover,
  type ObsidianBadgeTone,
  PageSkeleton,
  Segmented,
  SortHeader,
  StatusBadge,
  StatusGem,
  type StatusGemTone,
} from '@/components/Primitives'
import { RrgChart, type RrgFlowResonanceMeta } from '@/components/RrgChart'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { changeColor, money, percent } from '@/lib/format'
import { formatShortDate } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import { RotationPullbacksPanel } from './RotationPullbacksPanel'
import { SectorCapitalFlowPanel } from './SectorCapitalFlowPanel'
import { SectorDrawer } from './SectorDrawer'
import { SectorMomentumScatter } from './SectorMomentumScatter'
import {
  describeAssetClassBadge,
  FLOW_REGIME_META,
  formatBasketTooltip,
  formatSectorIdentity,
  isCoverageIncomplete,
  isSignificantOutflow,
  normalizeP3OverlayStatus,
  P3_STATUS_META,
  type P3SectorStatus,
  resolveAssetClass,
  resolveFlowRegime,
  type SectorAssetClass,
} from './sectorDisplay'
import { strength } from './sectorStyles'

export type { P3SectorStatus }

const SORT_KEYS = ['rel_1d', 'rel_1w', 'rel_1m', 'large_net', 'large_net_5d'] as const
type SortKey = (typeof SORT_KEYS)[number]
const GROUP_KEYS = ['xl', 'themes', 'styles'] as const
type GroupKey = (typeof GROUP_KEYS)[number]
const ASSET_CLASS_FILTERS = ['all', 'etf', 'basket'] as const
type AssetClassFilter = (typeof ASSET_CLASS_FILTERS)[number]
const CLUSTER_KEYS = ['all', 'ai_infra', 'software_frontier', 'consumer_defense', 'cyclical_bio'] as const
type ClusterFilter = (typeof CLUSTER_KEYS)[number]
const VIEW_KEYS = ['rrg', 'scatter', 'flows', 'pullbacks'] as const
type SectorStageView = (typeof VIEW_KEYS)[number]
type TrailPrefs = { periodByGroup: Record<GroupKey, 'day' | 'week'>; weeks: number; days: number }

function sanitizeSectorGapText(raw: string): string {
  return raw
    .replace(/\bhype_share_1w\b/gi, '1W 情绪股贡献')
    .replace(/\bhype_unverified_basket\b/gi, '篮子窄涨未验')
    .replace(/\bhype_unverified\b/gi, '窄涨未验')
}

const DEFAULT_TABS = [
  { value: 'xl', label: '11 GICS SPDR' },
  { value: 'themes', label: '核心赛道' },
  { value: 'styles', label: '风格' },
] as const

const ASSET_CLASS_PILLS: readonly { value: AssetClassFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'etf', label: '官方行业 ETF' },
  { value: 'basket', label: '主题精选篮子' },
]

const CLUSTER_PILLS: readonly { value: ClusterFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'ai_infra', label: 'AI底座' },
  { value: 'software_frontier', label: '软件前沿' },
  { value: 'consumer_defense', label: '消费防御' },
  { value: 'cyclical_bio', label: '周期国防' },
]

// Default trail length calibrated to 4 weeks / 3 days for readable RRG geometry (up to 12w / 20d).
const DEFAULT_TRAIL: TrailPrefs = {
  periodByGroup: { xl: 'week', themes: 'week', styles: 'week' },
  weeks: 4,
  days: 3,
}

const RRG_VS_SCATTER_EXPLAINER = [
  'RRG 星轨 vs 1M×3M 动量散点的核心区别：RRG 以相对强弱比率 (RS-Ratio) 与相对动量加速度 (RS-Momentum) 刻画顺时针周期轮动（改善 ↻ 领先 ↻ 转弱 ↻ 落后），擅长提前发现二阶拐点与主线交接。',
  '1M×3M 动量散点直接映射近 1 个月 vs 近 3 个月的纯超额收益快照（附 1W 位移尾箭），无周线平滑滞后，适合横向筛选绝对领涨者与中期回撤位，并已彻底与盘中资金流着色解耦。',
  '12 周轨道回放支持暂停、倍速与滑块逐周复盘；可选叠加外圈「资金光环」（绿环 = 1D+5D 持续流入，琥珀虚线 = 窄涨失真，玫红虚线 = 高位派发或持续流出），完整大单对比请切至「1D/5D 资金流」视图。',
] as const

function readIsoDate(value: unknown): string | null {
  return typeof value === 'string' && value.length >= 10 ? value : null
}

function readLagSessions(item: object): number {
  const raw = (item as { lag_sessions?: unknown }).lag_sessions
  return typeof raw === 'number' && Number.isFinite(raw) && raw >= 1 ? Math.round(raw) : 0
}

function resolveRrgLatestDate(
  data: object,
  trails: readonly { points: readonly { date: string }[] }[],
  period: 'day' | 'week',
): string | null {
  const explicit = readIsoDate(
    period === 'week'
      ? (data as { weekly_rrg_as_of?: unknown }).weekly_rrg_as_of
      : (data as { daily_rrg_as_of?: unknown }).daily_rrg_as_of,
  )
  if (explicit) return explicit
  let latest: string | null = null
  for (const trail of trails) {
    for (const pt of trail.points) {
      const candidate =
        period === 'week'
          ? (readIsoDate((pt as { close_date?: unknown }).close_date) ?? readIsoDate(pt.date))
          : readIsoDate(pt.date)
      if (candidate && (!latest || candidate > latest)) {
        latest = candidate
      }
    }
  }
  return latest
}

const SCATTER_EXPLAINER = [
  '1M×3M 动量散点 vs RRG 星轨的区别：散点图直接展示近 1 个月（纵轴）与近 3 个月（横轴）相对 SPY 超额收益，反映直观区间强弱，而 RRG 侧重顺时针动量周期拐点。',
  '本图已与盘中大单资金流完全解耦：气泡严格按自身 (3M, 1M) 象限着色（绿 = 强势延续、蓝 = 反转改善、琥珀 = 强势回撤、红 = 持续弱势），避免单日资金噪声混淆价格动量结构。',
  '气泡面积映射 5 日量比 (RVOL 5D)，尾箭指向 1 周前 → 今日的动量位移方向；查看当日 vs 5 日大单承接请切至右侧「1D/5D 资金流」视图。',
] as const

const COT_COLS: readonly DataTableColumn<CotRow>[] = [
  { id: 'sym', header: '合约', render: (r) => <><span className="font-mono font-medium text-primary">{r.symbol}</span><span className="ml-2 text-secondary">{r.label}</span></> },
  { id: 'net', header: '非商业净头寸', numeric: true, render: (r) => <span className={changeColor(r.net)}>{r.net == null ? '—' : `${r.net > 0 ? '+' : ''}${Math.round(r.net).toLocaleString('en-US')}`}</span> },
  { id: 'pct', header: '3 年分位', numeric: true, render: (r) => <span className="text-secondary">{r.percentile == null ? '—' : `${r.percentile.toFixed(0)}%`}</span> },
  { id: 'crowd', header: '拥挤度', render: (r) => (r.crowd ? <StatusBadge tone={r.crowd === '空头拥挤' ? 'neg' : 'warn'}>{r.crowd}</StatusBadge> : r.percentile != null ? <span className="text-secondary">中性</span> : <span className="text-muted">—</span>) },
  { id: 'asof', header: '截至', numeric: true, render: (r) => <span className="text-xs text-muted">{r.as_of ?? '—'}</span> },
]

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

export function SectorsPage({
  embedded = false,
  p3StatusBySymbol,
}: {
  embedded?: boolean
  p3StatusBySymbol?: Readonly<Record<string, P3SectorStatus>>
} = {}) {
  const query = useQuery(sectorsQuery)
  const market = useQuery(marketQuery)
  const [searchParams, setSearchParams] = useSearchParams()

  const rawGroup = searchParams.get('group')?.trim() ?? null
  const group: GroupKey = rawGroup && (GROUP_KEYS as readonly string[]).includes(rawGroup) ? (rawGroup as GroupKey) : 'xl'
  const rawClass = searchParams.get('class')?.trim() ?? null
  const parsedAssetClass: AssetClassFilter =
    rawClass && (ASSET_CLASS_FILTERS as readonly string[]).includes(rawClass) ? (rawClass as AssetClassFilter) : 'all'
  const rawCluster = searchParams.get('cluster')?.trim() ?? null
  const parsedCluster: ClusterFilter = rawCluster && (CLUSTER_KEYS as readonly string[]).includes(rawCluster) ? (rawCluster as ClusterFilter) : 'all'
  const parsedSymbol = (searchParams.get('symbol') ?? searchParams.get('etf'))?.trim().toUpperCase() || null
  const rawSort = searchParams.get('sort')?.trim() ?? null
  const sort: SortKey = rawSort && (SORT_KEYS as readonly string[]).includes(rawSort) ? (rawSort as SortKey) : 'rel_1w'
  const rawView = searchParams.get('view')?.trim().toLowerCase() ?? null
  const activeView: SectorStageView =
    rawView && (VIEW_KEYS as readonly string[]).includes(rawView) ? (rawView as SectorStageView) : 'rrg'
  const pullbacksQuery = useQuery({
    ...rotationPullbacksQuery,
    enabled: activeView === 'pullbacks',
  })

  const data = query.data as SectorsScreenWithP3 | undefined
  const resolvedP3StatusBySymbol = useMemo<Readonly<Record<string, P3SectorStatus>>>(() => {
    const merged: Record<string, P3SectorStatus> = {}
    const overlay = data?.p3_overlay
    if (overlay && typeof overlay === 'object') {
      for (const [sym, entry] of Object.entries(overlay)) {
        const normalized = normalizeP3OverlayStatus(entry?.status)
        if (normalized) {
          merged[sym.toUpperCase()] = normalized
        }
      }
    }
    if (p3StatusBySymbol) {
      for (const [sym, status] of Object.entries(p3StatusBySymbol)) {
        merged[sym.toUpperCase()] = status
      }
    }
    return merged
  }, [data?.p3_overlay, p3StatusBySymbol])
  const symbolOwnerGroup = useMemo<GroupKey | null>(() => {
    if (!data || !parsedSymbol) return null
    const req = data.groups.find((g) => g.key === group)
    if (req?.rows.some((r) => r.symbol.toUpperCase() === parsedSymbol)) return req.key as GroupKey
    return (data.groups.find((g) => g.rows.some((r) => r.symbol.toUpperCase() === parsedSymbol))?.key as GroupKey) ?? null
  }, [data, group, parsedSymbol])

  const selected = data ? (symbolOwnerGroup ? parsedSymbol : null) : parsedSymbol
  const effectiveGroup: GroupKey = symbolOwnerGroup ?? group

  const selectedThemesRow = useMemo(
    () =>
      data && selected && effectiveGroup === 'themes'
        ? data.groups.find((g) => g.key === 'themes')?.rows.find((r) => r.symbol.toUpperCase() === selected) ?? null
        : null,
    [data, effectiveGroup, selected],
  )
  const selAssetClass: SectorAssetClass | null = selectedThemesRow ? resolveAssetClass(selectedThemesRow) : null
  const selCluster = selectedThemesRow?.cluster ?? null

  const effectiveAssetClass: AssetClassFilter =
    effectiveGroup === 'themes' && !(data && parsedAssetClass !== 'all' && selected && selAssetClass !== parsedAssetClass)
      ? parsedAssetClass
      : 'all'

  const effectiveCluster: ClusterFilter =
    effectiveGroup === 'themes' && !(data && parsedCluster !== 'all' && selected && selCluster !== parsedCluster)
      ? parsedCluster
      : 'all'

  const [detailPeriod, setDetailPeriod] = useLocalStorageState<Period>('tb.sectors.detailPeriod', 'day')
  const [trailPrefs, setTrailPrefs] = useLocalStorageState<TrailPrefs>('tb.sectors.trail.v9', DEFAULT_TRAIL)
  const [hovered, setHovered] = useState<string | null>(null)
  const [drawerFocusWithin, setDrawerFocusWithin] = useState(false)

  useReportAiContext({
    page: 'sectors',
    subTab: `${effectiveGroup}:${activeView}`,
    focusSymbol: selected,
  })

  const patchParams = useCallback(
    (patch: {
      group?: GroupKey
      assetClass?: AssetClassFilter
      cluster?: ClusterFilter
      symbol?: string | null
      sort?: SortKey
      view?: SectorStageView
    }) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('etf')
          if (patch.group !== undefined) {
            if (patch.group === 'xl') next.delete('group')
            else next.set('group', patch.group)
            if (patch.group !== 'themes') {
              next.delete('class')
              next.delete('cluster')
            }
          }
          if (patch.assetClass !== undefined) {
            if (patch.assetClass === 'all') next.delete('class')
            else next.set('class', patch.assetClass)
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
          if (patch.view !== undefined) {
            if (patch.view === 'rrg') next.delete('view')
            else next.set('view', patch.view)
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
    if (effectiveGroup === 'xl') {
      if (searchParams.get('group') !== 'xl') d.delete('group')
    } else d.set('group', effectiveGroup)
    if (effectiveAssetClass === 'all') d.delete('class')
    else d.set('class', effectiveAssetClass)
    if (effectiveCluster === 'all') d.delete('cluster')
    else d.set('cluster', effectiveCluster)
    if (!selected) d.delete('symbol')
    else d.set('symbol', selected)
    if (sort === 'rel_1w') d.delete('sort')
    else d.set('sort', sort)
    if (activeView === 'rrg') {
      if (searchParams.get('view') !== 'rrg') d.delete('view')
    } else d.set('view', activeView)
    if (d.toString() !== searchParams.toString()) setSearchParams(d, { replace: true })
  }, [activeView, effectiveAssetClass, effectiveCluster, effectiveGroup, searchParams, selected, setSearchParams, sort])

  const selectSymbol = useCallback(
    (sym: string | null) => {
      patchParams({ symbol: sym })
      setHovered(null)
      if (!sym) {
        setDrawerFocusWithin(false)
      }
    },
    [patchParams],
  )

  const handleStageViewChange = useCallback(
    (next: SectorStageView) => {
      patchParams({ view: next })
    },
    [patchParams],
  )

  const themesRows = useMemo(
    () => data?.groups.find((g) => g.key === 'themes')?.rows ?? [],
    [data],
  )

  const tabs = useMemo(
    () => [
      { value: 'xl' as const, label: '11 GICS SPDR' },
      { value: 'themes' as const, label: themesRows.length > 0 ? `核心赛道 ${themesRows.length}` : '核心赛道' },
      { value: 'styles' as const, label: '风格' },
    ],
    [themesRows.length],
  )

  const assetClassCounts = useMemo<Record<AssetClassFilter, number>>(() => {
    let etf = 0
    let basket = 0
    for (const r of themesRows) {
      if (resolveAssetClass(r) === 'basket') basket += 1
      else etf += 1
    }
    return { all: themesRows.length, etf, basket }
  }, [themesRows])

  const classFilteredThemesRows = useMemo(
    () =>
      effectiveAssetClass === 'all'
        ? themesRows
        : themesRows.filter((r) => resolveAssetClass(r) === effectiveAssetClass),
    [effectiveAssetClass, themesRows],
  )

  const clusterCounts = useMemo(() => {
    const c: Record<ClusterFilter, number> = {
      all: 0,
      ai_infra: 0,
      software_frontier: 0,
      consumer_defense: 0,
      cyclical_bio: 0,
    }
    c.all = classFilteredThemesRows.length
    for (const r of classFilteredThemesRows) {
      if (r.cluster && r.cluster in c) c[r.cluster as ClusterFilter] += 1
    }
    return c
  }, [classFilteredThemesRows])

  const activeGroup = useMemo(() => {
    const found = data?.groups.find((g) => g.key === effectiveGroup)
    if (!found) return null
    let base = found.rows
    if (effectiveGroup === 'themes') {
      if (effectiveAssetClass !== 'all') {
        base = base.filter((r) => resolveAssetClass(r) === effectiveAssetClass)
      }
      if (effectiveCluster !== 'all') {
        base = base.filter((r) => r.cluster === effectiveCluster)
      }
    }
    const rows = sortDescNullLast(base, (r) => r[sort])
    return { ...found, rows }
  }, [data, effectiveAssetClass, effectiveCluster, effectiveGroup, sort])

  const selectedRow = useMemo(() => {
    if (!selected) return null
    const inActive = activeGroup?.rows.find((r) => r.symbol.toUpperCase() === selected)
    if (inActive) return inActive
    for (const g of data?.groups ?? []) {
      const match = g.rows.find((r) => r.symbol.toUpperCase() === selected)
      if (match) return match
    }
    return null
  }, [activeGroup, data?.groups, selected])

  const rowKeys = useMemo(() => activeGroup?.rows.map((r) => r.symbol) ?? [], [activeGroup])
  const { cursorKey, rowRef, scrollRow } = useRowCursor({
    keys: rowKeys,
    selected,
    onSelect: selectSymbol,
    enabled: Boolean(data) && !drawerFocusWithin && activeView !== 'pullbacks',
  })
  useEffect(() => {
    if (selected && rowKeys.includes(selected)) scrollRow(selected)
  }, [rowKeys, scrollRow, selected])

  const flowMetaBySymbol = useMemo<Record<string, RrgFlowResonanceMeta>>(() => {
    const map: Record<string, RrgFlowResonanceMeta> = {}
    for (const r of activeGroup?.rows ?? []) {
      map[r.symbol] = {
        flow_regime: resolveFlowRegime(r),
        is_local_hype: r.is_local_hype,
        large_net_pct_dv: r.large_net_pct_dv,
      }
    }
    return map
  }, [activeGroup])

  const shortLabelBySymbol = useMemo<Record<string, string | null | undefined>>(() => {
    const map: Record<string, string | null | undefined> = {}
    for (const r of activeGroup?.rows ?? []) {
      map[r.symbol] = r.short_label
    }
    return map
  }, [activeGroup])

  const handleGroupChange = useCallback(
    (next: GroupKey) => {
      const targetGroup = data?.groups.find((g) => g.key === next)
      const keepSymbol = Boolean(
        selected && targetGroup?.rows.some((r) => r.symbol.toUpperCase() === selected),
      )
      patchParams({
        group: next,
        assetClass: 'all',
        cluster: 'all',
        ...(keepSymbol ? {} : { symbol: null }),
      })
      if (!keepSymbol) {
        setHovered(null)
        setDrawerFocusWithin(false)
      }
    },
    [data, patchParams, selected],
  )

  const handleAssetClassChange = useCallback(
    (next: AssetClassFilter) => {
      const nextRows =
        next === 'all' ? themesRows : themesRows.filter((r) => resolveAssetClass(r) === next)
      const keepCluster =
        effectiveCluster === 'all' || nextRows.some((r) => r.cluster === effectiveCluster)
      const nextCluster: ClusterFilter = keepCluster ? effectiveCluster : 'all'
      const finalRows =
        nextCluster === 'all' ? nextRows : nextRows.filter((r) => r.cluster === nextCluster)
      const keepSymbol = Boolean(
        selected && finalRows.some((r) => r.symbol.toUpperCase() === selected),
      )
      patchParams({
        assetClass: next,
        cluster: nextCluster,
        ...(keepSymbol ? {} : { symbol: null }),
      })
      if (!keepSymbol) {
        setHovered(null)
        setDrawerFocusWithin(false)
      }
    },
    [effectiveCluster, patchParams, selected, themesRows],
  )

  const handleClusterChange = useCallback(
    (next: ClusterFilter) => {
      const finalRows =
        next === 'all'
          ? classFilteredThemesRows
          : classFilteredThemesRows.filter((r) => r.cluster === next)
      const keepSymbol = Boolean(
        selected && finalRows.some((r) => r.symbol.toUpperCase() === selected),
      )
      patchParams({
        cluster: next,
        ...(keepSymbol ? {} : { symbol: null }),
      })
      if (!keepSymbol) {
        setHovered(null)
        setDrawerFocusWithin(false)
      }
    },
    [classFilteredThemesRows, patchParams, selected],
  )

  if (query.isPending) return <PageSkeleton variant="sectors" />
  if (query.isError || !data) {
    return (
      <section aria-label="板块读取异常" className="rounded-lg border border-dashed border-border bg-surface p-4 text-table text-neg">
        {query.error?.message ?? '板块页读取失败'}
      </section>
    )
  }

  const groupLabel = (tabs.find((t) => t.value === effectiveGroup) ?? DEFAULT_TABS.find((t) => t.value === effectiveGroup))?.label ?? effectiveGroup
  const preferredPeriod = trailPrefs.periodByGroup[effectiveGroup] ?? 'week'
  const visibleSet = new Set(rowKeys)
  const isThemesFiltered =
    effectiveGroup === 'themes' && (effectiveAssetClass !== 'all' || effectiveCluster !== 'all')
  const filterTrails = (p: 'day' | 'week') =>
    data.trails
      .filter(
        (t) =>
          t.group === effectiveGroup &&
          t.period === p &&
          (!isThemesFiltered || visibleSet.has(t.symbol)),
      )
      .map((t) => {
        const identity = formatSectorIdentity(t.symbol, t.label, shortLabelBySymbol[t.symbol])
        return identity.extraSubtitle
          ? { ...t, label: `${identity.name} · ${identity.extraSubtitle}` }
          : t
      })
  const preferredTrails = filterTrails(preferredPeriod)
  const altPeriod: 'day' | 'week' = preferredPeriod === 'week' ? 'day' : 'week'
  const altTrails = preferredTrails.length === 0 ? filterTrails(altPeriod) : []
  const period: 'day' | 'week' = preferredTrails.length > 0 || altTrails.length === 0 ? preferredPeriod : altPeriod
  const trails = preferredTrails.length > 0 ? preferredTrails : altTrails
  const length = period === 'week' ? Math.max(2, Math.min(12, trailPrefs.weeks)) : Math.max(3, Math.min(20, trailPrefs.days))
  const rrgLatestDate = resolveRrgLatestDate(data, trails, period)
  const rrgShortDate = formatShortDate(rrgLatestDate)
  const tableShortDate = formatShortDate(data.as_of)
  const isWeeklyBehindTable = Boolean(
    period === 'week' && rrgLatestDate && data.as_of && rrgLatestDate < data.as_of,
  )
  const rrgSubtitle = rrgLatestDate
    ? period === 'week'
      ? isWeeklyBehindTable
        ? `${groupLabel} · 周线 · 截至 ${rrgShortDate ?? rrgLatestDate} 收盘（本周未完结）`
        : `${groupLabel} · 周线 · 截至 ${rrgShortDate ?? rrgLatestDate} 收盘`
      : `${groupLabel} · 日线 · 截至 ${rrgShortDate ?? rrgLatestDate}`
    : `${groupLabel} · ${period === 'week' ? '周线' : '日线'}（基准 SPY · 均衡坐标）`
  const pw = data.pullback_window
  const Heading = embedded ? 'h2' : 'h1'

  const rrgQuadCounts = { leading: 0, improving: 0, weakening: 0, lagging: 0 }
  for (const t of trails) {
    if (t.quadrant === '领先') rrgQuadCounts.leading += 1
    else if (t.quadrant === '改善') rrgQuadCounts.improving += 1
    else if (t.quadrant === '转弱') rrgQuadCounts.weakening += 1
    else rrgQuadCounts.lagging += 1
  }
  const rrgVerdictTone: ObsidianBadgeTone =
    rrgQuadCounts.leading + rrgQuadCounts.improving >= rrgQuadCounts.weakening + rrgQuadCounts.lagging &&
    trails.length > 0
      ? 'pos'
      : trails.length === 0
        ? 'neutral'
        : 'warn'
  const rrgVerdictHeadline =
    trails.length > 0
      ? `${groupLabel} ${period === 'week' ? '周线' : '日线'}：领先 ${rrgQuadCounts.leading} · 改善 ${rrgQuadCounts.improving} · 转弱 ${rrgQuadCounts.weakening} · 落后 ${rrgQuadCounts.lagging}（默认展示 ${length} ${period === 'week' ? '周' : '日'}星轨）`
      : `${groupLabel} 暂无 RRG 轨迹序列`

  const scatterQuadCounts = { leading: 0, rebounding: 0, weakening: 0, lagging: 0 }
  for (const r of activeGroup?.rows ?? []) {
    if (!isNum(r.rel_3m) || !isNum(r.rel_1m)) continue
    if (r.rel_3m >= 0 && r.rel_1m >= 0) scatterQuadCounts.leading += 1
    else if (r.rel_3m >= 0 && r.rel_1m < 0) scatterQuadCounts.weakening += 1
    else if (r.rel_3m < 0 && r.rel_1m < 0) scatterQuadCounts.lagging += 1
    else scatterQuadCounts.rebounding += 1
  }
  const scatterVerdictHeadline = `${groupLabel} 纯价格象限：强势延续 ${scatterQuadCounts.leading} · 反转改善 ${scatterQuadCounts.rebounding} · 强势回撤 ${scatterQuadCounts.weakening} · 持续弱势 ${scatterQuadCounts.lagging}`

  const content = (
    <div className={cn('flex flex-col gap-4', !embedded && 'mx-auto max-w-[1320px] px-5 pt-5 pb-6 sm:px-8')}>
      <section
        aria-label="顶部"
        className={cn(
          'flex flex-wrap items-center justify-between gap-2',
          embedded ? 'px-0.5 py-0.5' : 'tb-plate px-5 py-3',
        )}
      >
        <div className="flex flex-wrap items-center gap-3">
          {!embedded && (
            <Heading className="tb-hero-metallic text-heading font-semibold tracking-tight">板块轮动</Heading>
          )}
          <Segmented
            ariaLabel="板块组"
            value={effectiveGroup}
            options={tabs}
            onChange={handleGroupChange}
            size="xs"
          />
          {pw?.active && (
            <StatusBadge
              tone={pw.phase === 'rebound' ? 'info' : 'warn'}
              title={`SPX 回调窗口：${pw.t_high ?? '—'} → ${pw.t_low ?? '—'} · 距顶 ${pw.sessions_since_high ?? '—'} 交易日`}
            >
              <span aria-label="大盘回调窗口状态">
                SPX 回调·{pw.phase === 'rebound' ? '反弹期' : '下跌期'} {percent(pw.spx_drawdown_pct)}
                {pw.phase === 'rebound' && pw.spx_rebound_pct != null ? ` / ${percent(pw.spx_rebound_pct)}` : ''}
              </span>
            </StatusBadge>
          )}
        </div>
        <MethodologyPopover
          label="口径"
          title="板块轮动、纯动量散点与盘中大单口径"
          items={[
            {
              label: 'RRG 12 周星轨轮动（默认主视图）',
              detail: `RRG ${data.rrg_version} 锁定均衡（asinh）坐标并支持最长 12 周 / 20 日轨迹回放，基准 SPY，顺时针追踪「改善 → 领先 → 转弱 → 落后」周期拐点。`,
            },
            {
              label: '1M vs 3M 纯动量散点（已解耦资金流）',
              detail: `截至 ${data.as_of ?? '—'} · 篮子 ${data.basket_version}。严格按纯价格 (3M, 1M) 相对强弱象限着色，尾箭标示 1W → 今日动量位移方向。`,
            },
            {
              label: '二分类口径与 1D/5D 盘中大单',
              detail: '核心赛道清晰区分「官方行业 ETF」（完整 SEC N-PORT / SSGA 官方持仓）与「主题精选篮子」（Capped-CW 合成），大单代理基于长桥盘中快照聚合，不代表官方申赎。',
            },
          ]}
        />
      </section>

      {activeView === 'pullbacks' ? (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Segmented<SectorStageView>
              ariaLabel="轮动图表切换"
              value={activeView}
              options={[
                { value: 'rrg', label: 'RRG 星轨轮动' },
                { value: 'scatter', label: '1M×3M 动量散点' },
                { value: 'flows', label: '1D/5D 资金流' },
                { value: 'pullbacks', label: '轮动回调' },
              ]}
              onChange={handleStageViewChange}
              size="xs"
            />
            <span className="text-xs text-muted">
              {selected ? 'Esc 关闭抽屉' : '点击板块筹码滑出抽屉 · 点击行打开标的速览'}
            </span>
          </div>
          <RotationPullbacksPanel
            data={pullbacksQuery.data}
            isPending={pullbacksQuery.isPending}
            isError={pullbacksQuery.isError}
            errorMessage={pullbacksQuery.error?.message}
            onSelectSector={selectSymbol}
          />
        </div>
      ) : (
        <div className="grid items-start gap-4 xl:grid-cols-2">
          <DraggableContextBlock
            moduleId={`sectors:ranking:${effectiveGroup}`}
            kind="sector_ranking"
            title={`强弱与资金流排名 (${groupLabel})`}
            asOf={data.as_of ?? null}
            route="/market?tab=sectors"
            compact
          >
            <RankingTable
              effectiveGroup={effectiveGroup}
              assetClass={effectiveAssetClass}
              assetClassCounts={assetClassCounts}
              onAssetClassChange={handleAssetClassChange}
              cluster={effectiveCluster}
              clusterCounts={clusterCounts}
              onClusterChange={handleClusterChange}
              rows={activeGroup?.rows ?? []}
              flowsConnected={Boolean(data.flows_connected)}
              sort={sort}
              onSort={(k) => patchParams({ sort: k })}
              selected={selected}
              cursorKey={cursorKey}
              hovered={hovered}
              detailPeriod={detailPeriod}
              rowRef={rowRef}
              onHover={setHovered}
              onSelect={selectSymbol}
              p3StatusBySymbol={resolvedP3StatusBySymbol}
              rrgWeeklyShortDate={activeView === 'rrg' && isWeeklyBehindTable ? rrgShortDate : null}
              tableShortDate={isWeeklyBehindTable ? tableShortDate : null}
            />
          </DraggableContextBlock>

          <div className={cn('flex flex-col gap-3', embedded ? 'xl:sticky xl:top-[64px]' : 'xl:sticky xl:top-3')}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Segmented<SectorStageView>
                ariaLabel="轮动图表切换"
                value={activeView}
                options={[
                  { value: 'rrg', label: 'RRG 星轨轮动' },
                  { value: 'scatter', label: '1M×3M 动量散点' },
                  { value: 'flows', label: '1D/5D 资金流' },
                  { value: 'pullbacks', label: '轮动回调' },
                ]}
                onChange={handleStageViewChange}
                size="xs"
              />
              <span className="text-xs text-muted">
                {selected ? '↑/↓ 切换 · Esc 关闭抽屉' : '悬停联动 · 点击滑出成分抽屉'}
              </span>
            </div>

            {activeView === 'rrg' ? (
              <TelemetryPlate
                title="RRG 星轨轮动"
                subtitle={rrgSubtitle}
                ariaLabel="RRG 轮动"
                verdictHeadline={rrgVerdictHeadline}
                verdictTone={rrgVerdictTone}
                explainerTitle="RRG 星轨 vs 1M×3M 动量散点 · 怎么看"
                explainerSteps={RRG_VS_SCATTER_EXPLAINER}
                chartFocus={{
                  chartId: 'sectors-rrg',
                  title: `RRG 星轨轮动（${groupLabel} · ${period === 'week' ? '周线' : '日线'}）`,
                  summaryMetrics: {
                    group: groupLabel,
                    period,
                    trail_length: length,
                    leading: rrgQuadCounts.leading,
                    improving: rrgQuadCounts.improving,
                    weakening: rrgQuadCounts.weakening,
                    lagging: rrgQuadCounts.lagging,
                  },
                }}
              >
                <div className="flex flex-col gap-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5 text-xs">
                    <Segmented
                      ariaLabel="四象限周期"
                      value={period}
                      options={[
                        { value: 'week', label: '周线' },
                        { value: 'day', label: '日线' },
                      ]}
                      onChange={(n) =>
                        setTrailPrefs((p) => ({
                          ...p,
                          periodByGroup: { ...p.periodByGroup, [effectiveGroup]: n },
                        }))
                      }
                      size="xs"
                    />
                    <label className="flex items-center gap-2 text-secondary tabular-nums">
                      <span>
                        轨迹 {length} {period === 'week' ? '周' : '日'}
                      </span>
                      <input
                        type="range"
                        aria-label="轨迹长度"
                        className="w-24 accent-warn"
                        min={period === 'week' ? 2 : 3}
                        max={period === 'week' ? 12 : 20}
                        value={length}
                        onChange={(e) =>
                          setTrailPrefs((p) =>
                            period === 'week'
                              ? { ...p, weeks: Number(e.target.value) }
                              : { ...p, days: Number(e.target.value) },
                          )
                        }
                      />
                    </label>
                  </div>
                  <RrgChart
                    trails={trails}
                    count={length}
                    period={period}
                    hovered={hovered}
                    selected={selected}
                    onHover={setHovered}
                    onSelect={selectSymbol}
                    flowMetaBySymbol={flowMetaBySymbol}
                    shortLabelBySymbol={shortLabelBySymbol}
                    p3StatusBySymbol={effectiveGroup === 'xl' ? resolvedP3StatusBySymbol : undefined}
                  />
                </div>
              </TelemetryPlate>
            ) : activeView === 'scatter' ? (
              <TelemetryPlate
                title="1M vs 3M 纯动量散点"
                subtitle={`${groupLabel} · 纯价格相对强弱象限（已解耦资金流）`}
                ariaLabel="板块动量散点"
                verdictHeadline={scatterVerdictHeadline}
                verdictTone={scatterQuadCounts.leading >= scatterQuadCounts.lagging ? 'pos' : 'warn'}
                explainerTitle="1M×3M 纯动量散点 vs RRG · 怎么看"
                explainerSteps={SCATTER_EXPLAINER}
                chartFocus={{
                  chartId: 'sectors-momentum-scatter',
                  title: `1M vs 3M 纯动量散点（${groupLabel}）`,
                  summaryMetrics: {
                    group: groupLabel,
                    leading: scatterQuadCounts.leading,
                    rebounding: scatterQuadCounts.rebounding,
                    weakening: scatterQuadCounts.weakening,
                    lagging: scatterQuadCounts.lagging,
                  },
                }}
              >
                <SectorMomentumScatter
                  rows={activeGroup?.rows ?? []}
                  hovered={hovered}
                  selected={selected}
                  onHover={setHovered}
                  onSelect={selectSymbol}
                />
              </TelemetryPlate>
            ) : (
              <SectorCapitalFlowPanel
                rows={activeGroup?.rows ?? []}
                groupLabel={groupLabel}
                flowsConnected={Boolean(data.flows_connected)}
                hovered={hovered}
                selected={selected}
                onHover={setHovered}
                onSelect={selectSymbol}
              />
            )}
          </div>
        </div>
      )}

      <SmartMoneyDisclosure
        cotNote={market.data?.positioning.note}
        cotRows={market.data?.positioning.rows}
        cotLoading={market.isPending}
        cotError={market.isError}
      />
    </div>
  )

  const drawer = selected ? (
    <SectorDrawer
      symbol={selected}
      period={detailPeriod}
      onPeriodChange={setDetailPeriod}
      stretch={selectedRow?.stretch}
      rowMeta={selectedRow}
      onClose={() => selectSymbol(null)}
      onFocusWithinChange={setDrawerFocusWithin}
    />
  ) : null

  return embedded ? (
    <>
      {content}
      {drawer}
    </>
  ) : (
    <main className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain pb-24">
      {content}
      {drawer}
    </main>
  )
}

function resolveRankingRowTone(
  row: SectorRow,
  showRoseOutflowPill: boolean,
): { gemTone: StatusGemTone; accentVar: string } {
  if (showRoseOutflowPill) return { gemTone: 'neg', accentVar: 'var(--tb-neg)' }
  if (row.is_local_hype) return { gemTone: 'warn', accentVar: 'var(--tb-warn)' }
  if (isNum(row.rel_1w) && row.rel_1w > 0) return { gemTone: 'pos', accentVar: 'var(--tb-pos)' }
  if (isNum(row.rel_1w) && row.rel_1w < 0) return { gemTone: 'neg', accentVar: 'var(--tb-neg)' }
  return { gemTone: 'neutral', accentVar: 'var(--tb-info)' }
}

function RankingTable(p: {
  effectiveGroup: GroupKey
  assetClass: AssetClassFilter
  assetClassCounts: Record<AssetClassFilter, number>
  onAssetClassChange: (next: AssetClassFilter) => void
  cluster: ClusterFilter
  clusterCounts: Record<ClusterFilter, number>
  onClusterChange: (c: ClusterFilter) => void
  rows: SectorRow[]
  flowsConnected: boolean
  sort: SortKey
  onSort: (k: SortKey) => void
  selected: string | null
  cursorKey: string | null
  hovered: string | null
  detailPeriod: Period
  rowRef: (k: string) => (el: HTMLElement | null) => void
  onHover: (s: string | null) => void
  onSelect: (s: string) => void
  p3StatusBySymbol?: Readonly<Record<string, P3SectorStatus>>
  rrgWeeklyShortDate?: string | null
  tableShortDate?: string | null
}) {
  const qc = useQueryClient()
  const hoverPrefetchTimerRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (hoverPrefetchTimerRef.current !== null) {
        window.clearTimeout(hoverPrefetchTimerRef.current)
        hoverPrefetchTimerRef.current = null
      }
    }
  }, [])

  return (
    <section aria-label="强弱排名" className="tb-plate overflow-hidden">
      <div className="flex flex-col gap-2 border-b border-border bg-surface/80 px-3 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium text-primary">强弱与资金流排名</span>
            <StatusBadge
              tone={p.flowsConnected ? 'info' : 'neutral'}
              title="长桥盘中大单流向聚合代理，不代表 ETF 一级市场官方申赎净流入"
            >
              盘中大单代理
            </StatusBadge>
            {p.rrgWeeklyShortDate && p.tableShortDate && (
              <span
                data-testid="rrg-vs-table-date-chip"
                title="周线 RRG 仅统计已完成交易周，日线排名表格反映最新交易日收盘数据"
                className="inline-flex items-center rounded-md border border-dashed border-border-strong bg-elevated/70 px-2 py-0.5 font-mono text-xs text-secondary tabular-nums whitespace-nowrap"
              >
                RRG 周线 {p.rrgWeeklyShortDate} ｜ 表格日线 {p.tableShortDate}
              </span>
            )}
          </div>
          {p.effectiveGroup === 'themes' && (
            <div role="group" aria-label="赛道分类筛选" className="flex flex-wrap items-center gap-1">
              {ASSET_CLASS_PILLS.map((pill) => {
                const active = p.assetClass === pill.value
                return (
                  <button
                    key={pill.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => p.onAssetClassChange(pill.value)}
                    className={cn(
                      'inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs whitespace-nowrap transition-colors',
                      active
                        ? 'border-warn/45 bg-warn/12 font-medium text-warn'
                        : 'border-border bg-surface text-secondary hover:text-primary',
                    )}
                  >
                    <span>
                      {pill.label} ({p.assetClassCounts[pill.value]})
                    </span>
                  </button>
                )
              })}
            </div>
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
                  p.cluster === pill.value
                    ? 'border-warn/45 bg-warn/12 font-medium text-warn'
                    : 'border-border bg-surface text-secondary hover:text-primary',
                )}
              >
                <span>{pill.label}</span>
                {p.clusterCounts[pill.value] > 0 && (
                  <span className="font-mono tabular-nums opacity-75">{p.clusterCounts[pill.value]}</span>
                )}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="overflow-x-auto">
        <table
          className="w-full border-collapse text-table tabular-nums"
          aria-activedescendant={p.cursorKey ? `sector-row-${p.cursorKey}` : undefined}
        >
          <thead className="sticky top-0 z-10 bg-surface text-xs text-muted">
            <tr className="border-b border-border">
              <th className="h-9 px-2 text-left font-medium">板块</th>
              <th className="h-9 px-1 text-right font-semibold text-primary whitespace-nowrap">
                <SortHeader label="1D" active={p.sort === 'rel_1d'} onClick={() => p.onSort('rel_1d')} />
              </th>
              <th className="h-9 px-1 text-right font-medium whitespace-nowrap">
                <SortHeader label="1W" active={p.sort === 'rel_1w'} onClick={() => p.onSort('rel_1w')} />
              </th>
              <th className="h-9 px-1 text-right font-medium text-muted/80 whitespace-nowrap">
                <SortHeader label="1M" active={p.sort === 'rel_1m'} onClick={() => p.onSort('rel_1m')} />
              </th>
              <th
                className="h-9 px-1 text-right font-medium whitespace-nowrap"
                title="当日盘中大单净额与大单占成交额%（盘中大单代理，非官方申赎）"
              >
                <SortHeader label="当日大单" active={p.sort === 'large_net'} onClick={() => p.onSort('large_net')} />
              </th>
              <th
                className="h-9 px-2 text-right font-medium whitespace-nowrap"
                title="近 5 日容错累计大单净额（括号为实际有快照天数 k/5日）"
              >
                <SortHeader label="5D 累计" active={p.sort === 'large_net_5d'} onClick={() => p.onSort('large_net_5d')} />
              </th>
            </tr>
          </thead>
          <tbody>
            {p.rows.map((row) => {
              const sel = p.selected === row.symbol
              const assetClass = resolveAssetClass(row)
              const classBadge = describeAssetClassBadge(assetClass)
              const identity = formatSectorIdentity(row.symbol, row.label, row.short_label)
              const hasPctDv = isNum(row.large_net_pct_dv)
              const days5 = isNum(row.large_net_5d_days) ? Math.round(row.large_net_5d_days) : null
              const regime = resolveFlowRegime(row)
              const regimeMeta = regime !== 'unavailable' ? FLOW_REGIME_META[regime] : null
              const showIncomplete = isCoverageIncomplete(row)
              const showRoseOutflowPill =
                isSignificantOutflow(row.large_net_pct_dv) &&
                (regime === 'sustained_outflow' || regime === 'distribution')
              const { gemTone, accentVar } = resolveRankingRowTone(row, showRoseOutflowPill)
              const rowLag = readLagSessions(row)
              const rowShortDate = formatShortDate(row.as_of)
              const lagTooltip = `数据截至 ${row.as_of ?? '—'}，滞后主盘 ${rowLag} 交易日，不与今日美股直接横比`
              const p3Status = p.p3StatusBySymbol?.[row.symbol.toUpperCase()]
              const hasInlineBadges =
                p.effectiveGroup === 'themes' ||
                Boolean(p3Status) ||
                showIncomplete ||
                Boolean(row.is_local_hype) ||
                Boolean(row.is_high_beta_theme) ||
                row.weighting_mode === 'equal_weight_fallback'
              return (
                <tr
                  key={row.symbol}
                  id={`sector-row-${row.symbol}`}
                  data-symbol={row.symbol}
                  data-asset-class={assetClass}
                  ref={p.rowRef(row.symbol)}
                  aria-selected={sel}
                  style={{ '--row-accent': accentVar } as CSSProperties}
                  onPointerMove={(e) => {
                    const rect = e.currentTarget.getBoundingClientRect()
                    e.currentTarget.style.setProperty('--rx', `${(e.clientX - rect.left).toFixed(1)}px`)
                  }}
                  onClick={() => p.onSelect(row.symbol)}
                  onMouseEnter={() => {
                    p.onHover(row.symbol)
                    if (hoverPrefetchTimerRef.current !== null) {
                      window.clearTimeout(hoverPrefetchTimerRef.current)
                    }
                    hoverPrefetchTimerRef.current = window.setTimeout(() => {
                      hoverPrefetchTimerRef.current = null
                      void qc.prefetchQuery(sectorQuery(row.symbol, p.detailPeriod))
                    }, 250)
                  }}
                  onMouseLeave={() => {
                    if (hoverPrefetchTimerRef.current !== null) {
                      window.clearTimeout(hoverPrefetchTimerRef.current)
                      hoverPrefetchTimerRef.current = null
                    }
                    p.onHover(null)
                  }}
                  className={cn(
                    'tb-editorial-row h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors',
                    sel
                      ? 'bg-elevated/90 ring-1 ring-inset ring-warn/45'
                      : p.hovered === row.symbol
                        ? 'bg-hover/70'
                        : p.cursorKey === row.symbol
                          ? 'bg-elevated'
                          : 'hover:bg-hover/50',
                  )}
                >
                  <td className="max-w-[240px] px-2 py-1.5">
                    <div className="flex flex-col gap-0.5">
                      <span className="inline-flex min-w-0 items-center gap-1.5">
                        <StatusGem tone={gemTone} className="shrink-0" />
                        <span
                          className="inline-flex min-w-0 items-baseline gap-1 whitespace-nowrap"
                          title={assetClass === 'basket' ? formatBasketTooltip(row.symbol, row.label) : identity.dual}
                        >
                          <span className="truncate font-medium text-primary">{identity.name}</span>
                          {identity.name !== identity.code && (
                            <>
                              <span className="text-xs text-muted">·</span>
                              <span className="shrink-0 font-mono text-xs text-secondary">{identity.code}</span>
                            </>
                          )}
                        </span>
                        {rowLag >= 1 && (
                          <span
                            data-testid={`sector-lag-badge-${row.symbol}`}
                            title={lagTooltip}
                            className="inline-flex shrink-0"
                          >
                            <StatusBadge tone="stale" className="px-1.5 py-0">
                              T-{rowLag} · {rowShortDate ?? row.as_of ?? '—'}
                            </StatusBadge>
                          </span>
                        )}
                        {row.gap && (
                          <span
                            title={sanitizeSectorGapText(row.gap)}
                            aria-label={`数据缺口：${sanitizeSectorGapText(row.gap)}`}
                            className="inline-flex shrink-0 text-muted hover:text-primary"
                          >
                            <Info className="h-3.5 w-3.5" aria-hidden="true" />
                          </span>
                        )}
                      </span>
                      {hasInlineBadges && (
                        <div className="flex flex-wrap items-center gap-1 pl-3">
                          {p.effectiveGroup === 'themes' && (
                            <StatusBadge tone={classBadge.tone} title={classBadge.title} className="px-1.5 py-0">
                              {classBadge.label}
                            </StatusBadge>
                          )}
                          {p3Status && (() => {
                            const p3 = P3_STATUS_META[p3Status]
                            return (
                              <StatusBadge
                                tone={p3.tone}
                                title={`P3 周度行业轮动：${p3.label}`}
                                className="px-1.5 py-0"
                              >
                                {p3.label}
                              </StatusBadge>
                            )
                          })()}
                          {showIncomplete && (
                            <span
                              data-incomplete="true"
                              aria-label={`覆盖${row.bar_coverage_pct != null ? `${Math.round(row.bar_coverage_pct)}%` : '不足'}`}
                              title={`K线覆盖不足 · 当前覆盖 ${row.bar_coverage_pct != null ? `${Math.round(row.bar_coverage_pct)}%` : '—'}`}
                              className="font-mono text-xs text-muted tabular-nums"
                            >
                              覆盖{row.bar_coverage_pct != null ? `${Math.round(row.bar_coverage_pct)}%` : '—'}
                            </span>
                          )}
                          {row.is_local_hype && (
                            <StatusBadge
                              tone="warn"
                              title={`情绪股贡献 ${row.hype_share_1w != null ? `${(row.hype_share_1w * 100).toFixed(0)}%` : '—'}`}
                              className="px-1.5 py-0"
                            >
                              <span aria-label="窄涨失真警报">窄涨失真</span>
                            </StatusBadge>
                          )}
                          {row.is_high_beta_theme && (
                            <StatusBadge
                              tone="neutral"
                              title="主题高波动成分占比较高，但未触发窄涨失真"
                              className="border-border-strong bg-elevated px-1.5 py-0 text-secondary"
                            >
                              高弹性主题
                            </StatusBadge>
                          )}
                          {row.weighting_mode === 'equal_weight_fallback' && (
                            <StatusBadge tone="neutral" title="市值覆盖历史不足，回退等权基准" className="px-1.5 py-0">
                              EW
                            </StatusBadge>
                          )}
                        </div>
                      )}
                    </div>
                  </td>
                  <td
                    className={cn(
                      'px-1 py-1.5 text-right font-mono whitespace-nowrap',
                      rowLag >= 1 ? 'text-muted' : 'font-semibold',
                    )}
                    style={rowLag >= 1 ? undefined : strength(row.rel_1d)}
                    title={rowLag >= 1 ? lagTooltip : undefined}
                  >
                    {percent(row.rel_1d)}
                  </td>
                  <td className="px-1 py-1.5 text-right font-mono whitespace-nowrap" style={strength(row.rel_1w)}>
                    {percent(row.rel_1w)}
                  </td>
                  <td className="px-1 py-1.5 text-right font-mono opacity-75 whitespace-nowrap" style={strength(row.rel_1m)}>
                    {percent(row.rel_1m)}
                  </td>
                  <td className="px-1 py-1.5 text-right font-mono whitespace-nowrap">
                    <div className={cn('font-medium', changeColor(row.large_net))}>{money(row.large_net)}</div>
                    {hasPctDv && (
                      <div className="text-xs text-muted">
                        {row.large_net_pct_dv! > 0 ? '+' : ''}
                        {row.large_net_pct_dv!.toFixed(1)}%
                      </div>
                    )}
                  </td>
                  <td
                    className="px-2 py-1.5 text-right font-mono whitespace-nowrap"
                    title={regimeMeta ? `${regimeMeta.badge}：${regimeMeta.desc}` : undefined}
                  >
                    <div className={changeColor(row.large_net_5d)}>{money(row.large_net_5d)}</div>
                    <div className="mt-0.5 flex items-center justify-end gap-1">
                      {showRoseOutflowPill && (
                        <span
                          data-outflow-pill={regime}
                          className={cn(
                            'inline-flex items-center rounded border px-1.5 py-0 font-sans text-xs leading-tight whitespace-nowrap',
                            regime === 'sustained_outflow'
                              ? 'border-neg/40 bg-neg/12 text-neg'
                              : 'border-neg/30 bg-neg/10 text-neg',
                          )}
                        >
                          {regime === 'sustained_outflow' ? '持续流出' : '高位派发'}
                        </span>
                      )}
                      {row.large_net_5d != null && days5 != null && (
                        <span className="text-xs text-muted">({days5}/5日)</span>
                      )}
                    </div>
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

function SmartMoneyDisclosure(p: {
  cotNote?: string
  cotRows?: CotRow[]
  cotLoading: boolean
  cotError: boolean
}) {
  const [open, setOpen] = useState(false)

  const latestCot = p.cotRows?.map((r) => r.as_of).find(Boolean)
  const cotPreview = p.cotError
    ? 'COT 持仓读取失败'
    : !p.cotRows?.length
      ? '暂无 COT 持仓'
      : p.cotRows
          .slice(0, 3)
          .map(
            (r) =>
              `${r.symbol} ${r.crowd ?? (r.percentile != null ? '中性' : '—')} ${r.percentile != null ? `${r.percentile.toFixed(0)}%` : '—'}`,
          )
          .join(' · ')

  return (
    <section aria-label="聪明钱面板" className="tb-plate overflow-hidden">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-table transition-colors hover:bg-hover/60"
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          {open ? (
            <ChevronDown className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
          ) : (
            <ChevronRight className="h-4 w-4 shrink-0 text-secondary" aria-hidden="true" />
          )}
          <span className="shrink-0 font-medium text-primary">聪明钱 · CFTC COT 周度机构持仓</span>
          <span className="min-w-0 truncate text-xs text-secondary tabular-nums">
            {cotPreview}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {latestCot && <span className="font-mono text-xs text-muted">COT {formatShortDate(latestCot) ?? latestCot}</span>}
        </div>
      </button>

      {open && (
        <div className="border-t border-border p-4">
          <section aria-label="CFTC COT 机构持仓" className="flex flex-col gap-2.5">
            <span className="text-xs text-muted">{p.cotNote ?? 'CFTC 官方周度非商业持仓'}</span>
            {p.cotError ? (
              <p className="text-table text-neg">COT 持仓读取失败</p>
            ) : p.cotLoading && !p.cotRows ? (
              <p className="text-table text-secondary">正在读取 COT 持仓…</p>
            ) : (
              <DataTable
                columns={COT_COLS}
                rows={p.cotRows ?? []}
                getRowKey={(r) => r.symbol}
                emptyMessage="暂无 COT 持仓数据"
                stickyHeader={false}
                className="rounded-md border border-border"
              />
            )}
          </section>
        </div>
      )}
    </section>
  )
}
