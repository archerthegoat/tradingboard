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
  volatilityQuery,
} from '@/api/queries'
import { Disclosure, MethodNote, PageSkeleton, Segmented, SortHeader } from '@/components/Primitives'
import { RrgChart } from '@/components/RrgChart'
import { Sparkline } from '@/components/Sparkline'
import { changeColor, money, percent, ratio } from '@/lib/format'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { formatShortDate } from '@/lib/stale'
import { useLocalStorageState } from '@/lib/urlState'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import { SectorDrawer } from './SectorDrawer'
import { QUADRANT_STYLE, strength, TREND_STYLE } from './sectorStyles'
import { StretchScorecard } from './StretchScorecard'

const SORT_KEYS = ['rel_1d', 'rel_1w', 'rel_1m', 'rel_3m', 'rel_6m', 'drawdown', 'rvol_1d', 'rvol_5d', 'large_net'] as const
type SortKey = (typeof SORT_KEYS)[number]

const GROUP_KEYS = ['xl', 'themes', 'styles'] as const
type GroupKey = (typeof GROUP_KEYS)[number]

const TABS = [
  { value: 'xl', label: '标准 11' },
  { value: 'themes', label: '科技细分' },
  { value: 'styles', label: '风格' },
] as const

const RRG_PERIOD_OPTIONS = [
  { value: 'day', label: '日线' },
  { value: 'week', label: '周线' },
] as const

type TrailPrefs = {
  periodByGroup: Record<GroupKey, 'day' | 'week'>
  weeks: number
  days: number
}

const DEFAULT_TRAIL_PREFS: TrailPrefs = {
  periodByGroup: { xl: 'week', themes: 'day', styles: 'day' },
  weeks: 2,
  days: 3,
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
    rawGroup && (GROUP_KEYS as readonly string[]).includes(rawGroup) ? (rawGroup as GroupKey) : 'xl'

  const rawSymbol = searchParams.get('symbol')
  const rawLegacyEtf = searchParams.get('etf')
  const parsedSymbol = (rawSymbol ?? rawLegacyEtf)?.trim().toUpperCase() || null

  const rawSort = searchParams.get('sort')?.trim() ?? null
  const parsedSort: SortKey =
    rawSort && (SORT_KEYS as readonly string[]).includes(rawSort) ? (rawSort as SortKey) : 'rel_1w'

  const data = query.data
  const sort: SortKey = data && !data.flows_connected && parsedSort === 'large_net' ? 'rel_1w' : parsedSort

  // Prefer the requested group when a symbol appears in multiple tabs (e.g. XLP/XLV/XLU in both
  // `xl` and `themes`); otherwise fall back to the symbol's owning group for deep-links like
  // `/sectors?group=xl&symbol=SMH`.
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

  const [detailPeriod, setDetailPeriod] = useLocalStorageState<Period>('tb.sectors.detailPeriod', 'day')
  const [trailPrefs, setTrailPrefs] = useLocalStorageState<TrailPrefs>('tb.sectors.trail', DEFAULT_TRAIL_PREFS)
  const [hovered, setHovered] = useState<string | null>(null)
  // Scope RRG tab preference to the active symbol so external ⌘K/history switches open detail automatically.
  const [preferRrgForSymbol, setPreferRrgForSymbol] = useState<string | null>(null)
  const rightTab: 'rrg' | 'detail' = selected && preferRrgForSymbol !== selected ? 'detail' : 'rrg'

  const patchParams = useCallback(
    (patch: { group?: GroupKey; symbol?: string | null; sort?: SortKey }, replace = true) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          next.delete('etf')
          if (patch.group !== undefined) {
            if (patch.group === 'xl') next.delete('group')
            else next.set('group', patch.group)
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

  // Single atomic URL normalization pass (eliminates multi-effect setSearchParams clobbering).
  useEffect(() => {
    const desired = new URLSearchParams(searchParams)
    desired.delete('etf')
    if (effectiveGroup === 'xl') desired.delete('group')
    else desired.set('group', effectiveGroup)
    if (!selected) desired.delete('symbol')
    else desired.set('symbol', selected)
    if (sort === 'rel_1w') desired.delete('sort')
    else desired.set('sort', sort)

    if (desired.toString() !== searchParams.toString()) {
      setSearchParams(desired, { replace: true })
    }
  }, [effectiveGroup, searchParams, selected, setSearchParams, sort])

  const selectSymbol = useCallback(
    (sym: string | null) => {
      patchParams({ symbol: sym }, true)
      if (sym) {
        setPreferRrgForSymbol(null)
      } else {
        setHovered(null)
      }
    },
    [patchParams],
  )

  // Act On #1: when right pane is switched back to RRG while a sector remains selected,
  // <Inspector> is unmounted so SectorsPage owns the Esc-to-clear-selection handler.
  useEscHandler(
    ESC_PRIORITY.INSPECTOR,
    isDesktop && Boolean(selected) && rightTab === 'rrg',
    () => selectSymbol(null),
  )

  // Atomic group + symbol update so switching tabs while a sector is inspected never snaps back.
  const changeGroup = useCallback(
    (next: GroupKey) => {
      const clearSelection = Boolean(selected && symbolOwnerGroup !== next)
      patchParams(clearSelection ? { group: next, symbol: null } : { group: next }, true)
      if (clearSelection) {
        setPreferRrgForSymbol(null)
        setHovered(null)
      }
    },
    [patchParams, selected, symbolOwnerGroup],
  )

  const activeGroup = useMemo(() => {
    if (!data) return null
    const found = data.groups.find((g) => g.key === effectiveGroup)
    if (!found) return null
    return {
      ...found,
      rows: [...found.rows].sort((a, b) => {
        const av = a[sort]
        const bv = b[sort]
        if (av == null && bv == null) return 0
        if (av == null) return 1
        if (bv == null) return -1
        return bv - av
      }),
    }
  }, [data, effectiveGroup, sort])

  const rowKeys = useMemo(() => (activeGroup ? activeGroup.rows.map((r) => r.symbol) : []), [activeGroup])

  const { cursorKey, rowRef, scrollRow } = useRowCursor({
    keys: rowKeys,
    selected,
    onSelect: (sym) => selectSymbol(sym),
    enabled: Boolean(data),
  })

  // Scroll deep-linked / group-corrected symbol cleanly into view.
  useEffect(() => {
    if (selected && rowKeys.includes(selected)) {
      scrollRow(selected)
    }
  }, [rowKeys, scrollRow, selected])

  if (query.isPending) return <PageSkeleton variant="sectors" />
  if (query.isError || !data) return <p className="p-6 text-sm text-red-600">{query.error?.message ?? '板块页读取失败'}</p>

  const period = trailPrefs.periodByGroup[effectiveGroup] ?? (effectiveGroup === 'xl' ? 'week' : 'day')
  const length = period === 'week' ? trailPrefs.weeks : trailPrefs.days
  const setPeriod = (next: 'day' | 'week') =>
    setTrailPrefs((prev) => ({
      ...prev,
      periodByGroup: { ...prev.periodByGroup, [effectiveGroup]: next },
    }))
  const setLength = (next: number) =>
    setTrailPrefs((prev) => (period === 'week' ? { ...prev, weeks: next } : { ...prev, days: next }))

  const trails = data.trails.filter((t) => t.group === effectiveGroup && t.period === period)
  const showDockedDetail = isDesktop && Boolean(selected) && rightTab === 'detail'
  const showOverlayDetail = !isDesktop && Boolean(selected)

  const Heading = embedded ? 'h2' : 'h1'
  const content = (
    <div className={cn('flex flex-col gap-2.5', !embedded && 'mx-auto max-w-[1440px] p-3')}>
      <section
        aria-label="顶部"
        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3 py-1.5"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <Heading className="text-sm font-semibold">聪明钱与板块</Heading>
            <MethodNote label="口径" title="板块强弱与 RRG 规则">
              <div className="space-y-1.5">
                <p>截至 {data.as_of ?? '—'} · RRG 规则 {data.rrg_version}（基准 SPY）。</p>
                <p>相对强弱 = ETF 区间涨跌幅 − SPY 区间涨跌幅（百分点）。量比 = 当日/5日均量 ÷ 前 20 日均量。</p>
                <p>大单净额按单笔大小估算，属于盘中大单代理，不代表真实机构身份或一级市场申赎净流入。</p>
                <p>周线 RRG 和公开 StockCharts 图参数尚未对齐，当前版本参数先不改；日线沿用同一规则，表中象限始终为周线。</p>
              </div>
            </MethodNote>
            <Segmented ariaLabel="板块组" value={effectiveGroup} options={TABS} onChange={changeGroup} size="xs" />
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs">
            <div className="flex items-center gap-1.5">
              <span className="text-muted-foreground">RRG</span>
              <Segmented ariaLabel="四象限周期" value={period} options={RRG_PERIOD_OPTIONS} onChange={setPeriod} size="xs" />
            </div>
            <label className="flex items-center gap-1.5 text-muted-foreground tabular-nums">
              <span>
                轨迹 {length} {period === 'week' ? '周' : '日'}
              </span>
              <input
                type="range"
                aria-label="轨迹长度"
                className="w-20 accent-neutral-900"
                min={period === 'week' ? 2 : 3}
                max={period === 'week' ? 8 : 20}
                value={length}
                onChange={(e) => setLength(Number(e.target.value))}
              />
            </label>
          </div>
        </section>

        <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,58fr)_minmax(0,42fr)]">
          <Ranking
            data={data}
            activeGroup={activeGroup}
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
            {isDesktop && selected && (
              <div className="flex items-center justify-between gap-2">
                <Segmented
                  ariaLabel="右栏视图"
                  value={rightTab}
                  options={[
                    { value: 'rrg', label: 'RRG' },
                    { value: 'detail', label: `详情 · ${selected}` },
                  ]}
                  onChange={(next) => setPreferRrgForSymbol(next === 'rrg' ? selected : null)}
                  size="xs"
                />
                <span className="text-[11px] text-muted-foreground">↑/↓ 切换 · Esc 返回 RRG</span>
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
            ) : (
              <section aria-label="RRG 轮动" className="rounded-lg border bg-background p-2.5">
                <RrgChart
                  trails={trails}
                  count={length}
                  hovered={hovered}
                  selected={selected}
                  onHover={setHovered}
                  onSelect={(sym) => selectSymbol(sym)}
                />
                <p className="mt-1 flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>
                    {TABS.find((t) => t.value === effectiveGroup)?.label} · {period === 'week' ? '周线' : '日线'}（基准 SPY · {data.rrg_version}）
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
    <main className="min-h-0 flex-1 overflow-y-auto bg-neutral-50/60">
      {content}
      {overlay}
    </main>
  )
}

function Ranking({
  data,
  activeGroup,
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
  activeGroup: (SectorsScreen['groups'][number] & { rows: SectorRow[] }) | null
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
  const colCount = showFlowCol ? 11 : 10

  return (
    <section aria-label="强弱排名" className="overflow-x-auto rounded-lg border bg-background">
      <table className="w-full text-xs tabular-nums" aria-activedescendant={cursorKey ? `sector-row-${cursorKey}` : undefined}>
        <thead className="sticky top-0 z-10 bg-background text-[11px] text-muted-foreground">
          <tr className="border-b">
            <th className="px-2.5 py-1.5 text-left font-normal">板块</th>
            <th className="px-1.5 py-1.5 text-right font-normal">
              <SortHeader label="1日" active={sort === 'rel_1d'} onClick={() => onSort('rel_1d')} />
            </th>
            <th className="px-1.5 py-1.5 text-right font-normal">
              <SortHeader label="1周" active={sort === 'rel_1w'} onClick={() => onSort('rel_1w')} />
            </th>
            <th className="px-1.5 py-1.5 text-right font-normal">
              <SortHeader label="1月" active={sort === 'rel_1m'} onClick={() => onSort('rel_1m')} />
            </th>
            <th className="px-1.5 py-1.5 text-right font-normal">
              <SortHeader label="3月" active={sort === 'rel_3m'} onClick={() => onSort('rel_3m')} />
            </th>
            <th className="px-1.5 py-1.5 text-right font-normal">
              <SortHeader label="6月" active={sort === 'rel_6m'} onClick={() => onSort('rel_6m')} />
            </th>
            <th className="px-1.5 py-1.5 text-right font-normal">
              <SortHeader label="距52周高" active={sort === 'drawdown'} onClick={() => onSort('drawdown')} />
            </th>
            <th className="px-1.5 py-1.5 text-right font-normal whitespace-nowrap">
              <span className="inline-flex items-center gap-0.5">
                <SortHeader label="量比1d" active={sort === 'rvol_1d'} onClick={() => onSort('rvol_1d')} />
                <span aria-hidden="true">/</span>
                <SortHeader label="5d" active={sort === 'rvol_5d'} onClick={() => onSort('rvol_5d')} />
              </span>
            </th>
            {showFlowCol && (
              <th className="px-1.5 py-1.5 text-right font-normal">
                <SortHeader label="大单净额" active={sort === 'large_net'} onClick={() => onSort('large_net')} />
              </th>
            )}
            <th className="px-1.5 py-1.5 text-left font-normal">趋势</th>
            <th className="px-2 py-1.5 text-left font-normal">RRG</th>
          </tr>
        </thead>
        {activeGroup && (
          <tbody>
            <tr className="border-b bg-neutral-50">
              <td colSpan={colCount} className="px-2.5 py-1 text-[11px] font-medium text-muted-foreground">
                {activeGroup.title} · 已计算 {activeGroup.computed} / 共 {activeGroup.rows.length}
              </td>
            </tr>
            {activeGroup.rows.map((row: SectorRow) => {
              const isSelected = selected === row.symbol
              const isCursor = cursorKey === row.symbol && !isSelected
              const isHovered = hovered === row.symbol
              return (
                <tr
                  key={row.symbol}
                  id={`sector-row-${row.symbol}`}
                  ref={rowRef(row.symbol)}
                  aria-selected={isSelected}
                  onClick={() => onSelect(row.symbol)}
                  onMouseEnter={() => {
                    onHover(row.symbol)
                    void queryClient.prefetchQuery(sectorQuery(row.symbol, detailPeriod))
                  }}
                  onMouseLeave={() => onHover(null)}
                  className={cn(
                    'h-7 cursor-pointer border-b last:border-0 transition-colors',
                    isSelected
                      ? 'bg-neutral-100'
                      : isHovered
                        ? 'bg-neutral-100/75'
                        : isCursor
                          ? 'bg-neutral-50 ring-1 ring-inset ring-neutral-300'
                          : 'hover:bg-neutral-50',
                  )}
                >
                  <td className="px-2.5 py-1 whitespace-nowrap">
                    <span className="inline-flex items-center gap-1.5">
                      <span className="font-medium text-foreground">{row.symbol}</span>
                      <span className="text-muted-foreground">{row.label}</span>
                      {row.gap && (
                        <span
                          title={row.gap}
                          aria-label={`数据缺口：${row.gap}`}
                          className="inline-flex text-neutral-400 hover:text-foreground"
                        >
                          <Info className="h-3 w-3" aria-hidden="true" />
                        </span>
                      )}
                    </span>
                  </td>
                  {(['rel_1d', 'rel_1w', 'rel_1m', 'rel_3m', 'rel_6m'] as const).map((k) => (
                    <td key={k} className="px-1.5 py-1 text-right" style={strength(row[k])}>
                      {percent(row[k])}
                    </td>
                  ))}
                  <td className="px-1.5 py-1 text-right">{percent(row.drawdown)}</td>
                  <td className="px-1.5 py-1 text-right whitespace-nowrap text-muted-foreground">
                    <span className="text-foreground">{ratio(row.rvol_1d)}</span>
                    <span className="mx-0.5 text-neutral-300">/</span>
                    <span>{ratio(row.rvol_5d)}</span>
                  </td>
                  {showFlowCol && (
                    <td
                      className="px-1.5 py-1 text-right"
                      title={row.large_net_5d != null ? `5 日累计 ${money(row.large_net_5d)}` : undefined}
                    >
                      {row.large_net == null ? '' : money(row.large_net)}
                    </td>
                  )}
                  <td className={cn('px-1.5 py-1 whitespace-nowrap', TREND_STYLE[row.trend])}>{row.trend}</td>
                  <td className="px-2 py-1 whitespace-nowrap">
                    {row.quadrant ? (
                      <span className={cn('rounded px-1.5 py-0.5 text-[11px]', QUADRANT_STYLE[row.quadrant])}>
                        {row.quadrant}
                      </span>
                    ) : (
                      <span className="text-[11px] text-muted-foreground">历史不足</span>
                    )}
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
          <article key={card.key} aria-label={card.label} className="rounded-md border bg-background p-2.5">
            <div className="flex items-start justify-between gap-2">
              <span className="text-xs text-muted-foreground">{card.label}</span>
              {card.above_ma50 != null && (
                <span className={cn('text-xs', card.above_ma50 ? 'text-emerald-700' : 'text-red-700')}>
                  {card.above_ma50 ? '在 50 日线上' : '在 50 日线下'}
                </span>
              )}
            </div>
            <div className="mt-0.5 flex items-end justify-between gap-2">
              <span className="text-base font-semibold tabular-nums">
                {percent(card.change_1w)}
                <span className="ml-1 text-xs font-normal text-muted-foreground">近一周</span>
              </span>
              <Sparkline values={card.sparkline} width={84} height={24} className="text-neutral-400" />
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
    <span className="text-red-600">COT 持仓读取失败</span>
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
      badge={latestDate ? <span className="text-[11px] text-muted-foreground tabular-nums">截至 {formatShortDate(latestDate) ?? latestDate}</span> : undefined}
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b bg-neutral-50/50 px-3 py-1.5">
        <span className="text-xs font-medium">CFTC COT 机构持仓分位</span>
        <span className="text-[11px] text-muted-foreground">{note ?? 'CFTC 官方周度非商业持仓'}</span>
      </div>
      {error ? (
        <p className="p-3 text-xs text-red-600">COT 持仓读取失败</p>
      ) : loading && !rows ? (
        <p className="p-3 text-xs text-muted-foreground">正在读取 COT 持仓…</p>
      ) : !rows || rows.length === 0 ? (
        <p className="p-3 text-xs text-muted-foreground">暂无 COT 持仓数据</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead className="text-[11px] text-muted-foreground">
              <tr className="border-b">
                <th className="px-3 py-1.5 text-left font-normal">合约</th>
                <th className="px-2 py-1.5 text-right font-normal">非商业净头寸</th>
                <th className="px-2 py-1.5 text-left font-normal">3 年分位</th>
                <th className="px-2 py-1.5 text-left font-normal">拥挤度</th>
                <th className="px-3 py-1.5 text-right font-normal">截至</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.symbol} className="border-b last:border-0">
                  <td className="px-3 py-1.5">
                    <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-xs font-medium">{r.symbol}</span>
                    <span className="ml-2 text-xs text-foreground">{r.label}</span>
                  </td>
                  <td className={cn('px-2 py-1.5 text-right text-xs', changeColor(r.net))}>{signedContracts(r.net)}</td>
                  <td className="px-2 py-1.5">
                    <div className="flex items-center gap-2">
                      <div className="h-1.5 w-20 overflow-hidden rounded-full bg-neutral-100">
                        <div
                          className={cn(
                            'h-full rounded-full',
                            r.percentile == null
                              ? 'bg-neutral-300'
                              : r.crowd === '空头拥挤'
                                ? 'bg-red-600'
                                : r.crowd === '多头拥挤'
                                  ? 'bg-amber-500'
                                  : 'bg-sky-600',
                          )}
                          style={{ width: `${r.percentile == null ? 0 : Math.min(100, Math.max(0, r.percentile))}%` }}
                        />
                      </div>
                      <span className="text-xs text-muted-foreground">
                        {r.percentile == null ? '—' : `${r.percentile.toFixed(0)}%`}
                      </span>
                    </div>
                  </td>
                  <td className="px-2 py-1.5 text-xs whitespace-nowrap">
                    {r.crowd ? (
                      <span
                        className={cn(
                          'rounded px-1.5 py-0.5 font-medium',
                          r.crowd === '空头拥挤' ? 'bg-red-100 text-red-900' : 'bg-amber-100 text-amber-900',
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
                  <td className="px-3 py-1.5 text-right text-xs text-muted-foreground whitespace-nowrap">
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
    <span className="text-red-600">核心 ETF 大单流向读取失败</span>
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
        'rounded px-1.5 py-0.5 text-[11px] font-medium',
        panel.connected ? 'bg-emerald-50 text-emerald-700' : 'bg-neutral-100 text-muted-foreground',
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
          className="border-b bg-amber-50/70 px-3 py-1.5 text-[11px] leading-snug text-amber-950"
        >
          {panel.disclaimer}
        </p>
      )}
      {error ? (
        <p className="p-3 text-xs text-red-600">核心 ETF 大单流向读取失败</p>
      ) : loading && !panel ? (
        <p className="p-3 text-xs text-muted-foreground">正在读取核心 ETF 资金分布…</p>
      ) : !panel || panel.rows.length === 0 ? (
        <p className="p-3 text-xs text-muted-foreground">暂无核心 ETF 盘中大单流向快照</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-xs tabular-nums">
            <thead className="text-[11px] text-muted-foreground">
              <tr className="border-b">
                <th className="px-3 py-1.5 text-left font-normal">ETF</th>
                <th className="px-2 py-1.5 text-right font-normal">当日大单净额</th>
                <th className="px-2 py-1.5 text-right font-normal">5日累计</th>
                <th className="px-2 py-1.5 text-right font-normal">大单占比</th>
                <th className="px-3 py-1.5 text-right font-normal">截至</th>
              </tr>
            </thead>
            <tbody>
              {panel.rows.map((r) => (
                <tr key={r.symbol} className="border-b last:border-0">
                  <td className="px-3 py-1.5">
                    <span className="font-medium">{r.symbol}</span>
                    <span className="ml-2 text-xs text-muted-foreground">{r.label}</span>
                  </td>
                  <td className={cn('px-2 py-1.5 text-right text-xs font-medium', changeColor(r.large_net))}>
                    {money(r.large_net)}
                  </td>
                  <td className={cn('px-2 py-1.5 text-right text-xs', changeColor(r.large_net_5d))}>
                    {money(r.large_net_5d)}
                  </td>
                  <td className="px-2 py-1.5 text-right text-xs text-muted-foreground">
                    {r.large_share_pct == null ? '—' : `${r.large_share_pct.toFixed(1)}%`}
                  </td>
                  <td className="px-3 py-1.5 text-right text-xs text-muted-foreground whitespace-nowrap">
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
