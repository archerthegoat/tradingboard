import { useQueries, useQuery } from '@tanstack/react-query'
import type { Time } from 'lightweight-charts'
import { ChevronDown, ChevronLeft, ChevronUp, GitCompare, Layers, Search, Table2, X } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import {
  type QuantSplitMode,
  strategiesCompareQuery,
  type StrategyFamilyFdrSummaryModel,
  strategyTearsheetQuery,
} from '@/api/queries'
import type { ShadedZone } from '@/components/charts/chartPrimitives'
import { CATEGORICAL_8, CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import type { ChartSeriesConfig } from '@/components/charts/LightweightChartWrapper'
import { type SyncedGroupPane, SyncedPaneGroup } from '@/components/charts/SyncedPaneGroup'
import { Segmented, type SegmentedOption, SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { type ChartRange, TEARSHEET_RANGE_OPTIONS } from '@/lib/chartRange'
import { useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import {
  buildEnrichedStrategyRows,
  type EnrichedStrategyRow,
  fmtFixed,
  fmtPctVal,
  fmtPpVal,
  MAX_STRATEGY_OVERLAY,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_STATUS_META,
  STRATEGY_VERDICT_META,
  type StrategyGroup,
  type StrategyObjective,
  type StrategyStatus,
} from './quantHelpers'
import { isFiniteNum, SPLIT_MODE_META } from './v4QuantFormat'

type MatrixSortKey = 'priority' | 'cagr_b' | 'sharpe_b' | 'mdd_b' | 'gates'

const CORR_OPTIONS: readonly SegmentedOption<'total' | 'active'>[] = [
  { value: 'total', label: '总收益相关性' },
  { value: 'active', label: '主动收益相关性' },
]

function renderVerdictPill(row: EnrichedStrategyRow, protocolVersion?: string) {
  if (row.rec.promotable_trial_id != null) {
    return <StatusBadge tone="pos">可上线</StatusBadge>
  }
  if (row.latestVerdict) {
    const meta = STRATEGY_VERDICT_META[row.latestVerdict]
    return (
      <div className="inline-flex items-center justify-end gap-1">
        <StatusBadge tone={meta?.tone ?? 'neutral'}>{meta?.label ?? row.latestVerdict}</StatusBadge>
        {row.isLegacyProtocol && (
          <StatusBadge
            tone="warn"
            title={`该裁决来自旧协议 ${row.reportProtocol ?? '历史版本'}，需在当前协议${protocolVersion ? `（${protocolVersion}）` : ''}下重新探索入账`}
          >
            {row.legacyVersionTag ? `${row.legacyVersionTag} 待重验` : '待重验'}
          </StatusBadge>
        )}
      </div>
    )
  }
  return <span className="text-xs text-muted">未试验</span>
}

/**
 * Dual-mode Strategy Directory:
 * - `variant="rail"`: sticky 276px War-Room selector rail with `j`/`k` cursor, micro-gate strips, and 1-click multi-compare checkboxes.
 * - `variant="table"`: full 8-column sortable leaderboard matrix + inline 2-pane Multi-Strategy Comparator.
 */
export function StrategyDirectory({
  groups,
  families,
  protocolVersion,
  selectedGroupKey,
  onSelectStrategy,
  variant = 'table',
  overlayIds: controlledOverlayIds,
  onOverlayIdsChange,
  onCollapseRail,
  onOpenFullTable,
}: {
  groups: StrategyGroup[]
  families: StrategyFamilyFdrSummaryModel[]
  protocolVersion?: string
  selectedGroupKey: string | null
  onSelectStrategy: (key: string) => void
  variant?: 'table' | 'rail'
  overlayIds?: number[]
  onOverlayIdsChange?: (next: number[]) => void
  onCollapseRail?: () => void
  onOpenFullTable?: () => void
}) {
  const { openQuickFact } = useQuickFact()
  const searchInputRef = useRef<HTMLInputElement | null>(null)
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const [collapsed, setCollapsed] = useState(false)
  const [statusFilter, setStatusFilter] = useState<'all' | StrategyStatus>('all')
  const [objectiveFilter, setObjectiveFilter] = useState<'all' | StrategyObjective>('all')
  const [searchText, setSearchText] = useState('')
  const [sortKey, setSortKey] = useState<MatrixSortKey>('priority')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')
  const [localOverlayIds, setLocalOverlayIds] = useState<number[]>([])

  const overlayIds = controlledOverlayIds ?? localOverlayIds
  const setOverlayIds = (updater: number[] | ((prev: number[]) => number[])) => {
    const next = typeof updater === 'function' ? updater(overlayIds) : updater
    if (onOverlayIdsChange) onOverlayIdsChange(next)
    else setLocalOverlayIds(next)
  }

  const enrichedRows = useMemo(
    () => buildEnrichedStrategyRows(groups, families, protocolVersion),
    [families, groups, protocolVersion],
  )

  const filteredAndSorted = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    const list = enrichedRows.filter((row) => {
      if (statusFilter !== 'all' && row.rec.status !== statusFilter) return false
      if (objectiveFilter !== 'all' && row.rec.objective_enum !== objectiveFilter) return false
      if (q && !`${row.group.key} ${row.group.name} ${row.symbols.join(' ')}`.toLowerCase().includes(q)) return false
      return true
    })
    if (sortKey === 'priority') return list
    const dir = sortDir === 'desc' ? -1 : 1
    const valOf = (r: EnrichedStrategyRow): number | null =>
      sortKey === 'cagr_b'
        ? r.cagrBPct
        : sortKey === 'sharpe_b'
          ? r.sharpeB
          : sortKey === 'mdd_b'
            ? r.mddBPct != null
              ? -Math.abs(r.mddBPct)
              : null
            : r.gateProgress.passedCount
    return [...list].sort((a, b) => {
      const va = valOf(a)
      const vb = valOf(b)
      if (va == null && vb == null) return a.group.key.localeCompare(b.group.key)
      if (va == null) return 1
      if (vb == null) return -1
      return va === vb ? a.group.key.localeCompare(b.group.key) : (va - vb) * dir
    })
  }, [enrichedRows, objectiveFilter, searchText, sortDir, sortKey, statusFilter])

  const visibleKeys = useMemo(() => filteredAndSorted.map((r) => r.group.key), [filteredAndSorted])
  const { cursorKey, rowRef } = useRowCursor({
    keys: visibleKeys,
    selected: selectedGroupKey,
    onSelect: onSelectStrategy,
    enabled: visibleKeys.length > 0 && (variant === 'rail' || !collapsed),
  })

  const toggleSort = (key: MatrixSortKey) => {
    if (sortKey === key) setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
    else {
      setSortKey(key)
      setSortDir('desc')
    }
  }
  const toggleOverlayId = (id: number) => {
    setOverlayIds((prev) =>
      prev.includes(id)
        ? prev.filter((x) => x !== id)
        : prev.length >= MAX_STRATEGY_OVERLAY
          ? prev
          : [...prev, id],
    )
  }

  const activeRowMap = useMemo(() => new Map(enrichedRows.map((r) => [r.rec.id, r])), [enrichedRows])
  const validOverlayIds = useMemo(() => overlayIds.filter((id) => activeRowMap.has(id)), [activeRowMap, overlayIds])
  const selectedRow = enrichedRows.find((r) => r.group.key === selectedGroupKey) ?? null

  if (variant === 'rail') {
    return (
      <aside
        aria-label="策略排行榜矩阵"
        className="tb-glass flex flex-col overflow-hidden rounded-xl xl:sticky xl:top-4 xl:max-h-[calc(100vh-108px)]"
      >
        <div className="flex flex-col gap-2 border-b border-border p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary">
              <Layers className="h-4 w-4 text-info" aria-hidden="true" />
              <span>策略列表</span>
              <span className="font-mono text-xs text-muted">({filteredAndSorted.length}/{groups.length})</span>
            </span>
            <div className="flex items-center gap-1">
              {onOpenFullTable && (
                <button
                  type="button"
                  onClick={onOpenFullTable}
                  title="展开完整 8 列策略排行榜"
                  className="inline-flex h-7 items-center gap-1 rounded border border-border bg-canvas/80 px-2 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <Table2 className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>排行表</span>
                </button>
              )}
              {onCollapseRail && (
                <button
                  type="button"
                  onClick={onCollapseRail}
                  aria-label="收起策略侧栏"
                  title="收起侧栏以扩展图表视野"
                  className="inline-flex h-7 w-7 items-center justify-center rounded border border-border bg-canvas/80 text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          <div className="relative">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted" aria-hidden="true" />
            <input
              ref={searchInputRef}
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="筛选策略或标的 (/)…"
              aria-label="筛选策略"
              className="h-8 w-full rounded-md border border-border-strong bg-canvas pr-2.5 pl-8 text-xs text-primary placeholder:text-muted outline-none focus:border-info"
            />
          </div>

          <div className="grid grid-cols-2 gap-1.5">
            <select
              aria-label="策略状态筛选"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as 'all' | StrategyStatus)}
              className="h-7 rounded-md border border-border bg-canvas px-2 text-xs text-primary outline-none focus:border-info"
            >
              <option value="all">全部状态</option>
              <option value="promoted">已晋升 ({enrichedRows.filter((r) => r.rec.status === 'promoted').length})</option>
              <option value="backtested">已试验 ({enrichedRows.filter((r) => r.rec.status === 'backtested').length})</option>
              <option value="draft">草稿 ({enrichedRows.filter((r) => r.rec.status === 'draft').length})</option>
            </select>
            <select
              aria-label="主目标筛选"
              value={objectiveFilter}
              onChange={(e) => setObjectiveFilter(e.target.value as 'all' | StrategyObjective)}
              className="h-7 rounded-md border border-border bg-canvas px-2 text-xs text-primary outline-none focus:border-info"
            >
              <option value="all">全部目标</option>
              <option value="risk_adjusted">风险调整</option>
              <option value="drawdown">控回撤</option>
              <option value="dip_buy">抄底投放</option>
            </select>
          </div>

          {validOverlayIds.length > 0 && (
            <div className="flex items-center justify-between gap-2 rounded-md border border-sky-500/30 bg-sky-500/12 px-2.5 py-1 text-xs text-info">
              <span className="inline-flex items-center gap-1.5">
                <GitCompare className="h-3.5 w-3.5" aria-hidden="true" />
                <span>叠加对比 {validOverlayIds.length}/{MAX_STRATEGY_OVERLAY}</span>
              </span>
              <button
                type="button"
                onClick={() => setOverlayIds([])}
                aria-label="清除叠加选择"
                className="text-xs text-secondary hover:text-primary"
              >
                清除
              </button>
            </div>
          )}
        </div>

        <div className="flex-1 overflow-y-auto">
          {filteredAndSorted.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs text-muted">
              {groups.length === 0 ? '尚无策略快照' : '当前筛选无匹配策略'}
            </div>
          ) : (
            <div className="divide-y divide-border">
              {filteredAndSorted.map((row) => {
                const isSelected = selectedGroupKey === row.group.key
                const isCursor = cursorKey === row.group.key
                const isChecked = validOverlayIds.includes(row.rec.id)
                const stMeta = STRATEGY_STATUS_META[row.rec.status]
                return (
                  <div
                    key={row.group.key}
                    ref={rowRef(row.group.key)}
                    onClick={() => onSelectStrategy(row.group.key)}
                    className={cn(
                      'flex cursor-pointer flex-col gap-1.5 px-3 py-2.5 transition-colors',
                      isSelected
                        ? 'border-l-2 border-l-sky-400 bg-sky-500/12'
                        : isCursor
                          ? 'bg-hover/70'
                          : 'hover:bg-hover/50',
                    )}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <input
                          type="checkbox"
                          checked={isChecked}
                          disabled={!isChecked && validOverlayIds.length >= MAX_STRATEGY_OVERLAY}
                          onChange={() => toggleOverlayId(row.rec.id)}
                          onClick={(e) => e.stopPropagation()}
                          aria-label={`叠加对比 ${row.group.key}`}
                          className="h-3.5 w-3.5 shrink-0 cursor-pointer rounded border-border-strong bg-canvas accent-sky-400 disabled:opacity-40"
                        />
                        <span aria-hidden="true" className={cn('h-2 w-2 shrink-0 rounded-full', stMeta.dot)} />
                        <button
                          type="button"
                          aria-label={`${row.group.name} (${row.group.key})`}
                          aria-current={isSelected ? 'true' : undefined}
                          onClick={(e) => {
                            e.stopPropagation()
                            onSelectStrategy(row.group.key)
                          }}
                          className="min-w-0 truncate text-left text-table font-semibold text-primary hover:text-info"
                        >
                          {row.group.name}
                        </button>
                      </div>
                      <span
                        className={cn(
                          'shrink-0 font-mono text-xs font-semibold tabular-nums',
                          row.cagrBPct == null ? 'text-muted' : row.cagrBPct >= 0 ? 'text-pos' : 'text-neg',
                        )}
                      >
                        {fmtPctVal(row.cagrBPct, 1, true)}
                      </span>
                    </div>

                    <div className="flex items-center justify-between gap-2 pl-5 text-xs tabular-nums">
                      <div className="flex min-w-0 items-center gap-1">
                        {row.symbols.slice(0, 2).map((sym) => (
                          <button
                            key={sym}
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation()
                              openQuickFact(sym)
                            }}
                            className="rounded border border-border bg-canvas/80 px-1.5 py-0 font-mono text-xs text-secondary hover:border-info hover:text-info"
                          >
                            {sym}
                          </button>
                        ))}
                        {row.symbols.length > 2 && <span className="font-mono text-muted">+{row.symbols.length - 2}</span>}
                      </div>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <div
                          className="flex items-center gap-0.5"
                          aria-label={`门控进度 ${row.gateProgress.passedCount}/${row.gateProgress.totalCount}`}
                        >
                          {row.gateProgress.gates.map((g) => (
                            <span
                              key={g.id}
                              title={`${g.label}: ${g.observedLabel}`}
                              className={cn(
                                'inline-block h-2 w-1 rounded-[1px]',
                                g.status === 'pass' ? 'bg-emerald-400' : g.status === 'fail' ? 'bg-rose-400/80' : 'bg-elevated',
                              )}
                            />
                          ))}
                        </div>
                        <span className="font-mono text-xs text-secondary">
                          {row.gateProgress.passedCount}/{row.gateProgress.totalCount}
                        </span>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </div>
      </aside>
    )
  }

  return (
    <div className="flex flex-col gap-3">
      <section aria-label="策略排行榜矩阵" className="tb-glass overflow-hidden rounded-xl">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary whitespace-nowrap">
              <Layers className="h-4 w-4 text-info" aria-hidden="true" />
              <span>策略排行榜</span>
              <StatusBadge tone="neutral">{filteredAndSorted.length}/{groups.length}</StatusBadge>
            </span>

            {collapsed && selectedRow && (
              <span className="inline-flex items-center gap-2 text-xs text-secondary tabular-nums">
                <strong className="text-primary">{selectedRow.group.name}</strong>
                <span className="font-mono text-muted">{selectedRow.group.key}</span>
                <StatusBadge tone="info">
                  {selectedRow.gateProgress.passedCount}/{selectedRow.gateProgress.totalCount} 门控
                </StatusBadge>
              </span>
            )}

            {!collapsed && (
              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="策略状态筛选"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value as 'all' | StrategyStatus)}
                  className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-primary focus:outline-none focus:ring-1 focus:ring-ring"
                >
                  <option value="all">全部状态 ({groups.length})</option>
                  <option value="promoted">已晋升 ({enrichedRows.filter((r) => r.rec.status === 'promoted').length})</option>
                  <option value="backtested">已试验 ({enrichedRows.filter((r) => r.rec.status === 'backtested').length})</option>
                  <option value="draft">草稿 ({enrichedRows.filter((r) => r.rec.status === 'draft').length})</option>
                </select>
                <select
                  aria-label="主目标筛选"
                  value={objectiveFilter}
                  onChange={(e) => setObjectiveFilter(e.target.value as 'all' | StrategyObjective)}
                  className="h-8 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-primary focus:outline-none focus:ring-1 focus:ring-ring"
                >
                  <option value="all">全部目标</option>
                  <option value="risk_adjusted">风险调整</option>
                  <option value="drawdown">控回撤</option>
                  <option value="dip_buy">抄底投放</option>
                </select>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {validOverlayIds.length > 0 && (
              <StatusBadge tone="info">
                <GitCompare className="h-3.5 w-3.5" aria-hidden="true" />
                <span>叠加对比 {validOverlayIds.length}/{MAX_STRATEGY_OVERLAY}</span>
                <button type="button" onClick={() => setOverlayIds([])} aria-label="清除叠加选择" className="ml-1 hover:text-primary">
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </StatusBadge>
            )}
            {!collapsed && (
              <div className="relative">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted" aria-hidden="true" />
                <input
                  ref={searchInputRef}
                  type="text"
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  placeholder="筛选策略 Key、名称或标的…"
                  aria-label="筛选策略"
                  className="h-8 w-52 rounded-md border border-border-strong bg-canvas pr-2.5 pl-8 text-xs text-primary placeholder:text-muted outline-none focus:border-info"
                />
              </div>
            )}
            <button
              type="button"
              onClick={() => setCollapsed((v) => !v)}
              aria-expanded={!collapsed}
              className="inline-flex h-8 items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 text-xs text-secondary hover:bg-hover hover:text-primary"
            >
              <span>{collapsed ? '展开列表' : '收起列表'}</span>
              {collapsed ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />}
            </button>
          </div>
        </div>

        {!collapsed &&
          (filteredAndSorted.length === 0 ? (
            <div className="px-4 py-6 text-center text-table text-muted">
              {groups.length === 0 ? '尚无已保存的声明式量化策略（CLI: tb strategies create / explore）' : '当前筛选条件下无匹配策略。'}
            </div>
          ) : (
            <div className="max-h-[300px] overflow-auto">
              <table className="w-full border-collapse text-table tabular-nums" aria-label="策略横向指标排行表">
                <thead className="sticky top-0 z-10 border-b border-border bg-surface text-xs text-secondary">
                  <tr>
                    <th className="h-9 w-12 px-2.5 text-center font-medium whitespace-nowrap">叠加</th>
                    <th className="h-9 px-3 text-left font-medium whitespace-nowrap">策略 / 标的</th>
                    <th className="h-9 px-2.5 text-left font-medium whitespace-nowrap">目标</th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">
                      <SortHeader label="年化 / 超额" active={sortKey === 'cagr_b'} direction={sortDir} onClick={() => toggleSort('cagr_b')} />
                    </th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">
                      <SortHeader label="夏普" active={sortKey === 'sharpe_b'} direction={sortDir} onClick={() => toggleSort('sharpe_b')} />
                    </th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">
                      <SortHeader label="最大回撤" active={sortKey === 'mdd_b'} direction={sortDir} onClick={() => toggleSort('mdd_b')} />
                    </th>
                    <th className="h-9 px-2.5 text-left font-medium whitespace-nowrap">
                      <SortHeader label="门控进度" active={sortKey === 'gates'} direction={sortDir} onClick={() => toggleSort('gates')} align="left" />
                    </th>
                    <th className="h-9 px-3 text-right font-medium whitespace-nowrap">结论</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAndSorted.map((row) => {
                    const isSelected = selectedGroupKey === row.group.key
                    const isCursor = cursorKey === row.group.key
                    const isChecked = validOverlayIds.includes(row.rec.id)
                    const stMeta = STRATEGY_STATUS_META[row.rec.status]
                    const objMeta = STRATEGY_OBJECTIVE_META[row.rec.objective_enum]
                    return (
                      <tr
                        key={row.group.key}
                        ref={rowRef(row.group.key)}
                        aria-selected={isSelected}
                        onClick={() => onSelectStrategy(row.group.key)}
                        className={cn(
                          'h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors',
                          isSelected ? 'bg-hover' : isCursor ? 'bg-hover/70' : 'hover:bg-hover/60',
                        )}
                      >
                        <td className="px-2.5 py-2 text-center" onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            checked={isChecked}
                            disabled={!isChecked && validOverlayIds.length >= MAX_STRATEGY_OVERLAY}
                            onChange={() => toggleOverlayId(row.rec.id)}
                            aria-label={`叠加对比 ${row.group.key}`}
                            className="h-4 w-4 cursor-pointer rounded border-border-strong bg-canvas accent-sky-400 disabled:opacity-40"
                          />
                        </td>
                        <td className="max-w-[280px] px-3 py-2">
                          <div className="flex items-center gap-2">
                            <span aria-hidden="true" className={cn('h-2 w-2 shrink-0 rounded-full', stMeta.dot)} />
                            <button
                              type="button"
                              aria-label={`${row.group.name} (${row.group.key})`}
                              aria-current={isSelected ? 'true' : undefined}
                              onClick={(e) => {
                                e.stopPropagation()
                                onSelectStrategy(row.group.key)
                              }}
                              className="truncate text-left font-semibold text-primary hover:text-info"
                            >
                              {row.group.name}
                            </button>
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 pl-4 text-xs text-muted">
                            <span className="font-mono">
                              {row.group.key} v{row.rec.version}
                            </span>
                            {row.symbols.slice(0, 3).map((sym) => (
                              <button
                                key={sym}
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  openQuickFact(sym)
                                }}
                                className="rounded border border-border bg-canvas px-1.5 py-0 font-mono text-xs text-secondary hover:border-info hover:text-info"
                              >
                                {sym}
                              </button>
                            ))}
                            {row.symbols.length > 3 && <span className="font-mono">+{row.symbols.length - 3}</span>}
                          </div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <StatusBadge tone={objMeta.tone}>{objMeta.shortLabel}</StatusBadge>
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap">
                          <div className={cn('font-medium', row.cagrBPct == null ? 'text-muted' : row.cagrBPct >= 0 ? 'text-pos' : 'text-neg')}>
                            {fmtPctVal(row.cagrBPct, 2, true)}
                          </div>
                          {row.activeCagrPp != null && (
                            <div className={cn('text-xs', row.activeCagrPp > 0 ? 'text-pos' : row.activeCagrPp < 0 ? 'text-neg' : 'text-muted')}>
                              {fmtPpVal(row.activeCagrPp, 1, true)}
                            </div>
                          )}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap text-primary">
                          {fmtFixed(row.sharpeB, 2, true)}
                        </td>
                        <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap">
                          {row.mddBPct != null ? <span className="text-neg">-{row.mddBPct.toFixed(1)}%</span> : <span className="text-muted">—</span>}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <div
                              className="flex items-center gap-0.5"
                              aria-label={`门控进度 ${row.gateProgress.passedCount}/${row.gateProgress.totalCount}`}
                            >
                              {row.gateProgress.gates.map((g) => (
                                <span
                                  key={g.id}
                                  title={`${g.label}: ${g.observedLabel}`}
                                  className={cn(
                                    'inline-block h-2.5 w-1.5 rounded-[1px]',
                                    g.status === 'pass' ? 'bg-emerald-400' : g.status === 'fail' ? 'bg-rose-400/80' : 'bg-elevated',
                                  )}
                                />
                              ))}
                            </div>
                            <span className="font-mono text-xs text-secondary">
                              {row.gateProgress.passedCount}/{row.gateProgress.totalCount}
                            </span>
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right whitespace-nowrap">{renderVerdictPill(row, protocolVersion)}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ))}
      </section>

      {controlledOverlayIds === undefined && validOverlayIds.length >= 2 && (
        <MultiStrategyOverlayCard ids={validOverlayIds} rowMap={activeRowMap} onClear={() => setOverlayIds([])} />
      )}
    </div>
  )
}

/**
 * Upgraded 2-Pane Synced Multi-Strategy Comparator:
 * - Synchronized Normalized Equity (top) + Underwater Drawdown (bottom) via `SyncedPaneGroup`
 * - Range selector (`1Y/3Y/5Y/10Y/MAX`), Linear/Log toggle, Crisis Shading, optional Bench B reference
 * - Automatically switches to `full_unsealed` when ALL selected strategies are promoted (fail-closed `dev_only` otherwise)
 */
export function MultiStrategyOverlayCard({
  ids,
  rowMap,
  onClear,
}: {
  ids: number[]
  rowMap: Map<number, EnrichedStrategyRow>
  onClear: () => void
}) {
  const [range, setRange] = useState<ChartRange>('MAX')
  const [scaleMode, setScaleMode] = useState<'normal' | 'log'>('normal')
  const [showZones, setShowZones] = useState(true)
  const [showBenchB, setShowBenchB] = useState(true)
  const [corrBasis, setCorrBasis] = useState<'total' | 'active'>('total')

  const compareSplit: QuantSplitMode = useMemo(
    () => (ids.length >= 2 && ids.every((id) => rowMap.get(id)?.rec.status === 'promoted') ? 'full_unsealed' : 'dev_only'),
    [ids, rowMap],
  )

  const compareQuery = useQuery({ ...strategiesCompareQuery(ids, compareSplit), enabled: ids.length >= 2 })
  const leadTearsheetQuery = useQuery({
    ...strategyTearsheetQuery(ids[0] ?? 0, compareSplit, 'daily'),
    enabled: ids.length >= 2 && (ids[0] ?? 0) > 0,
  })
  const fallbackQueries = useQueries({
    queries: ids.map((id) => ({
      ...strategyTearsheetQuery(id, compareSplit, 'daily'),
      enabled: !compareQuery.isPending && !compareQuery.data,
    })),
  })

  const { equitySeries, ddSeries, compareItems, commonRangeLabel, corrMatrix, crisisZones } = useMemo(() => {
    const cmp = compareQuery.data
    const leadTs = leadTearsheetQuery.data
    const zones: ShadedZone[] = (leadTs?.crisis_windows ?? []).map((w) => ({
      key: w.key,
      start: w.start as Time,
      end: w.end as Time,
      fill: CHART_COLORS.crisisBand,
    }))

    const buildBenchBRef = (dates: readonly string[]) => {
      if (!showBenchB || !leadTs || leadTs.series.dates.length < 2 || dates.length < 2) return null
      const idxMap = new Map(leadTs.series.dates.map((d, i) => [d, i]))
      const firstEq = dates
        .map((d) => {
          const i = idxMap.get(d)
          return i != null ? leadTs.series.equity_bench_b[i] : null
        })
        .find((v): v is number => isFiniteNum(v) && v > 0)
      if (!firstEq) return null
      const eqPts: Array<{ time: string; value: number }> = []
      const ddPts: Array<{ time: string; value: number }> = []
      let maxDdAbs = 0
      for (const d of dates) {
        const i = idxMap.get(d)
        if (i == null) continue
        const eq = leadTs.series.equity_bench_b[i]
        const dd = leadTs.series.underwater_dd_bench_b[i]
        if (isFiniteNum(eq)) eqPts.push({ time: d, value: eq / firstEq })
        if (isFiniteNum(dd)) {
          maxDdAbs = Math.max(maxDdAbs, Math.abs(dd))
          ddPts.push({ time: d, value: dd })
        }
      }
      const scaledDd = maxDdAbs > 0 && maxDdAbs <= 1.0001 ? ddPts.map((p) => ({ time: p.time, value: p.value * 100 })) : ddPts
      return eqPts.length >= 2 ? { eqPts, ddPts: scaledDd } : null
    }

    if (cmp && Array.isArray(cmp.dates) && cmp.dates.length > 1 && Array.isArray(cmp.items) && cmp.items.length >= 2) {
      const benchRef = buildBenchBRef(cmp.dates)
      const eqBuilt: ChartSeriesConfig[] = cmp.items.map((item, idx) => {
        const pts = cmp.dates
          .map((d, i) => ({ time: d, value: item.normalized_equity_b[i] }))
          .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
        return {
          id: `cmp-eq-${item.strategy_id}`,
          label: `${item.strategy_key} v${item.version}`,
          kind: 'line',
          color: CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info,
          glow: idx === 0,
          lineWidth: 2,
          data: pts,
          formatValue: (v) => `${v.toFixed(2)}×`,
        }
      })
      const ddBuilt: ChartSeriesConfig[] = cmp.items.map((item, idx) => {
        const rawPts = cmp.dates
          .map((d, i) => ({ time: d, value: item.underwater_dd_b[i] }))
          .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
        const maxAbs = rawPts.reduce((a, p) => Math.max(a, Math.abs(p.value)), 0)
        const pts = maxAbs > 0 && maxAbs <= 1.0001 ? rawPts.map((p) => ({ time: p.time, value: p.value * 100 })) : rawPts
        return {
          id: `cmp-dd-${item.strategy_id}`,
          label: `${item.strategy_key} v${item.version}`,
          kind: 'line',
          color: CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info,
          lineWidth: 2,
          data: pts,
          formatValue: (v) => `${v.toFixed(1)}%`,
        }
      })

      if (benchRef) {
        eqBuilt.push({
          id: 'cmp-bench-b',
          label: 'Bench B 参考',
          kind: 'line',
          color: CHART_COLORS.benchB,
          lineStyle: 'dashed',
          lineWidth: 1,
          data: benchRef.eqPts,
          formatValue: (v) => `${v.toFixed(2)}×`,
        })
        if (benchRef.ddPts.length >= 2) {
          ddBuilt.push({
            id: 'cmp-dd-bench-b',
            label: 'Bench B 回撤',
            kind: 'line',
            color: CHART_COLORS.benchB,
            lineStyle: 'dashed',
            lineWidth: 1,
            data: benchRef.ddPts,
            formatValue: (v) => `${v.toFixed(1)}%`,
          })
        }
      }

      return {
        equitySeries: eqBuilt,
        ddSeries: ddBuilt,
        compareItems: cmp.items,
        commonRangeLabel:
          cmp.common_start && cmp.common_end
            ? `${cmp.common_start} ~ ${cmp.common_end}（${cmp.n_common_sessions} 日重叠）`
            : `${cmp.dates.length} 日`,
        corrMatrix: cmp.correlation_matrix,
        crisisZones: zones,
      }
    }

    const loaded = fallbackQueries
      .map((q) => q.data)
      .filter((d): d is NonNullable<typeof d> => d != null && d.series.dates.length > 1)
    if (loaded.length < 2) {
      return {
        equitySeries: [] as ChartSeriesConfig[],
        ddSeries: [] as ChartSeriesConfig[],
        compareItems: ids
          .map((id) => rowMap.get(id))
          .filter((r): r is EnrichedStrategyRow => r != null)
          .map((r) => ({
            strategy_id: r.rec.id,
            strategy_key: r.group.key,
            version: r.rec.version,
            cagr_b_pct: r.cagrBPct,
            active_cagr_pp: r.activeCagrPp,
            hac_sharpe_b: r.sharpeB,
            mdd_b_pct: r.mddBPct,
          })),
        commonRangeLabel: null,
        corrMatrix: null,
        crisisZones: zones,
      }
    }

    let common = new Set(loaded[0]!.series.dates)
    for (let i = 1; i < loaded.length; i += 1) {
      const s = new Set(loaded[i]!.series.dates)
      common = new Set([...common].filter((d) => s.has(d)))
    }
    const commonDates = [...common].sort()
    const eqBuilt: ChartSeriesConfig[] = loaded.map((ts, idx) => {
      const idxMap = new Map(ts.series.dates.map((d, i) => [d, i]))
      const firstEq =
        commonDates.map((d) => ts.series.equity_b[idxMap.get(d)!]).find((v): v is number => isFiniteNum(v) && v > 0) ?? 1
      const data = commonDates.map((d) => {
        const raw = ts.series.equity_b[idxMap.get(d)!]
        return isFiniteNum(raw) ? { time: d, value: raw / firstEq } : { time: d }
      })
      return {
        id: `fb-eq-${ts.strategy_id}`,
        label: `${ts.strategy_key} v${ts.version}`,
        kind: 'line',
        color: CATEGORICAL_8[idx % CATEGORICAL_8.length],
        glow: idx === 0,
        lineWidth: 2,
        data,
        formatValue: (v) => `${v.toFixed(2)}×`,
      }
    })
    const ddBuilt: ChartSeriesConfig[] = loaded.map((ts, idx) => {
      const idxMap = new Map(ts.series.dates.map((d, i) => [d, i]))
      const data = commonDates.map((d) => {
        const raw = ts.series.underwater_dd_b[idxMap.get(d)!]
        if (!isFiniteNum(raw)) return { time: d }
        return { time: d, value: Math.abs(raw) <= 1.0001 ? raw * 100 : raw }
      })
      return {
        id: `fb-dd-${ts.strategy_id}`,
        label: `${ts.strategy_key} v${ts.version}`,
        kind: 'line',
        color: CATEGORICAL_8[idx % CATEGORICAL_8.length],
        lineWidth: 2,
        data,
        formatValue: (v) => `${v.toFixed(1)}%`,
      }
    })

    return {
      equitySeries: eqBuilt,
      ddSeries: ddBuilt,
      compareItems: loaded.map((ts) => {
        const r = rowMap.get(ts.strategy_id)
        return {
          strategy_id: ts.strategy_id,
          strategy_key: ts.strategy_key,
          version: ts.version,
          cagr_b_pct: r?.cagrBPct ?? null,
          active_cagr_pp: r?.activeCagrPp ?? null,
          hac_sharpe_b: r?.sharpeB ?? null,
          mdd_b_pct: r?.mddBPct ?? null,
        }
      }),
      commonRangeLabel:
        commonDates.length >= 2 ? `${commonDates[0]} ~ ${commonDates[commonDates.length - 1]}（${commonDates.length} 日重叠）` : null,
      corrMatrix: null,
      crisisZones: zones,
    }
  }, [compareQuery.data, fallbackQueries, ids, leadTearsheetQuery.data, rowMap, showBenchB])

  const syncedPanes = useMemo<SyncedGroupPane[]>(() => {
    if (equitySeries.length < 2) return []
    return [
      {
        id: 'compare-equity',
        title: '归一化净值叠加 (1.00×)',
        height: 240,
        priceScaleMode: scaleMode,
        series: equitySeries,
        zones: crisisZones,
        priceLines: [{ price: 1, color: CHART_COLORS.gridStrong, title: '1.00×' }],
        testId: 'multi-strategy-overlay-chart',
      },
      {
        id: 'compare-drawdown',
        title: '同步水下回撤对比 (%)',
        height: 136,
        priceScaleMode: 'normal',
        series: ddSeries,
        zones: crisisZones,
        priceLines: [{ price: 0, color: CHART_COLORS.gridStrong, title: '0%' }],
        testId: 'multi-strategy-drawdown-chart',
      },
    ]
  }, [crisisZones, ddSeries, equitySeries, scaleMode])

  const activeMatrix = corrMatrix ? (corrBasis === 'active' ? corrMatrix.active_return_corr : corrMatrix.total_return_corr) : null
  const splitMeta = SPLIT_MODE_META[compareSplit]

  return (
    <section aria-label="多策略叠加对比卡" className="tb-glass flex flex-col gap-3 rounded-xl p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-body font-semibold text-primary">多策略双联叠加对比 ({ids.length} 组)</h3>
          <StatusBadge tone={compareSplit === 'full_unsealed' ? 'pos' : 'info'}>{splitMeta.shortLabel}</StatusBadge>
          {commonRangeLabel && <span className="font-mono text-xs text-muted">{commonRangeLabel}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {leadTearsheetQuery.data && (
            <button
              type="button"
              aria-pressed={showBenchB}
              onClick={() => setShowBenchB((v) => !v)}
              className={cn(
                'rounded-md border px-2.5 py-1 text-xs transition-colors',
                showBenchB
                  ? 'border-border-strong bg-hover font-medium text-primary'
                  : 'border-border bg-canvas text-secondary hover:text-primary',
              )}
            >
              Bench B 参考
            </button>
          )}
          <button
            type="button"
            onClick={onClear}
            className="rounded-md border border-border-strong bg-canvas px-2.5 py-1 text-xs text-secondary hover:bg-hover hover:text-primary"
          >
            关闭对比
          </button>
        </div>
      </div>

      {syncedPanes.length >= 2 && (
        <SyncedPaneGroup
          panes={syncedPanes}
          range={range}
          rangeOptions={TEARSHEET_RANGE_OPTIONS}
          onRangeChange={setRange}
          priceScaleMode={scaleMode}
          onPriceScaleModeChange={setScaleMode}
          showZones={showZones}
          onShowZonesChange={crisisZones.length > 0 ? setShowZones : undefined}
        />
      )}

      <div className="grid gap-3 xl:grid-cols-2">
        <div className="overflow-x-auto rounded-md border border-border bg-canvas">
          <table className="w-full border-collapse text-table tabular-nums" aria-label="多策略核心指标并排表">
            <thead className="border-b border-border bg-surface text-xs text-secondary">
              <tr>
                <th className="h-9 px-3 text-left font-medium">策略</th>
                <th className="h-9 px-2.5 text-right font-medium">年化 CAGR</th>
                <th className="h-9 px-2.5 text-right font-medium">超额收益</th>
                <th className="h-9 px-2.5 text-right font-medium">夏普</th>
                <th className="h-9 px-3 text-right font-medium">最大回撤</th>
              </tr>
            </thead>
            <tbody>
              {compareItems.map((it, idx) => (
                <tr key={it.strategy_id} className="h-10 border-b border-border last:border-b-0">
                  <td className="px-3 py-2 font-mono text-primary whitespace-nowrap">
                    <span
                      className="mr-2 inline-block h-2.5 w-2.5 rounded-full"
                      style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }}
                    />
                    {it.strategy_key} v{it.version}
                  </td>
                  <td
                    className={cn(
                      'px-2.5 py-2 text-right font-mono',
                      it.cagr_b_pct == null ? 'text-muted' : it.cagr_b_pct > 0 ? 'text-pos' : it.cagr_b_pct < 0 ? 'text-neg' : 'text-primary',
                    )}
                  >
                    {fmtPctVal(it.cagr_b_pct, 2, true)}
                  </td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtPpVal(it.active_cagr_pp, 2, true)}</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtFixed(it.hac_sharpe_b, 2, true)}</td>
                  <td className="px-3 py-2 text-right font-mono text-neg">
                    {it.mdd_b_pct != null ? `-${Math.abs(it.mdd_b_pct).toFixed(1)}%` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {corrMatrix && activeMatrix && activeMatrix.length >= 2 && (
          <div className="flex flex-col gap-2 rounded-md border border-border bg-canvas p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-semibold text-primary">策略相关性矩阵</span>
              <Segmented ariaLabel="相关性矩阵口径" value={corrBasis} options={CORR_OPTIONS} onChange={setCorrBasis} size="xs" />
            </div>
            <table className="w-full border-separate border-spacing-1 font-mono text-xs tabular-nums" aria-label="策略相关性矩阵表">
              <thead>
                <tr className="text-secondary">
                  <th className="px-2 py-1 text-left font-normal" />
                  {corrMatrix.labels.map((lb) => (
                    <th key={lb} className="max-w-[100px] truncate px-2 py-1 text-right font-normal">
                      {lb}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {corrMatrix.labels.map((lb, rIdx) => (
                  <tr key={lb}>
                    <td className="max-w-[100px] truncate px-2 py-1 text-secondary">{lb}</td>
                    {corrMatrix.labels.map((_, cIdx) => {
                      const rho = activeMatrix[rIdx]?.[cIdx] ?? null
                      return (
                        <td
                          key={`${rIdx}-${cIdx}`}
                          style={darkCorrCellStyle(rho, rIdx === cIdx)}
                          className="rounded px-2 py-1.5 text-right"
                        >
                          {rIdx === cIdx ? '1.00' : rho != null && Number.isFinite(rho) ? rho.toFixed(2) : '—'}
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}
