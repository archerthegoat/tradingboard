import {
  ChevronDown,
  ChevronRight,
  ChevronUp,
  FlaskConical,
  GitCompare,
  Layers,
  Search,
  ShieldCheck,
  MessageSquareText,
  Table2,
  X,
} from 'lucide-react'
import { Fragment, useMemo, useRef, useState } from 'react'
import type { StrategyFamilyFdrSummaryModel } from '@/api/queries'
import { SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { useSearchFocusTarget } from '@/lib/hotkeysStore'
import { useRowCursor } from '@/lib/useRowCursor'
import { cn } from '@/lib/utils'
import {
  classifyStrategySwimlane,
  extractPrimaryBlockCode,
  formatResearchBlockGroupLabel,
} from './quantContracts'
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
import { StrategyCombinerCard } from './StrategyCombinerCard'

export { StrategyCombinerCard as MultiStrategyOverlayCard }

type MatrixSortKey = 'priority' | 'cagr_b' | 'sharpe_b' | 'mdd_b' | 'gates'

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
 * Dual-mode v7.0 3-Swimlane Strategy Directory:
 * - Swimlane ①: `实盘运行中` (`promoted`)
 * - Swimlane ②: `已过硬门控 · 待人工解封 OOS` (`promote_eligible` / `pass_dev` / `promotable`)
 * - Swimlane ③: `研发淘汰 / 研究池` (collapsed by default, grouped by primary `block_code`)
 * Supports 2–5 multi-strategy selection feeding `StrategyCombinerCard`.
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
  onOpenFullTable,
  blockFilter = null,
  onBlockFilterChange,
}: {
  groups: StrategyGroup[]
  families: StrategyFamilyFdrSummaryModel[]
  protocolVersion?: string
  selectedGroupKey: string | null
  onSelectStrategy: (key: string) => void
  variant?: 'table' | 'rail'
  overlayIds?: number[]
  onOverlayIdsChange?: (next: number[]) => void
  onOpenFullTable?: () => void
  blockFilter?: string | null
  onBlockFilterChange?: (next: string | null) => void
}) {
  const { openQuickFact } = useQuickFact()
  const searchInputRef = useRef<HTMLInputElement | null>(null)
  useSearchFocusTarget(() => searchInputRef.current?.focus())

  const [collapsed, setCollapsed] = useState(false)
  const [researchOpenManual, setResearchOpenManual] = useState(false)
  const [legacyV10Open, setLegacyV10Open] = useState(false)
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
      if (blockFilter !== null && extractPrimaryBlockCode(row) !== blockFilter) return false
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
  }, [blockFilter, enrichedRows, objectiveFilter, searchText, sortDir, sortKey, statusFilter])

  // Partition into 3 crystal-clear swimlanes + separate legacy strategy-proto-v1.0 rows
  const { liveRows, readyRows, researchRows, researchByBlock, legacyV10Rows } = useMemo(() => {
    const live: EnrichedStrategyRow[] = []
    const ready: EnrichedStrategyRow[] = []
    const research: EnrichedStrategyRow[] = []
    const legacy: EnrichedStrategyRow[] = []
    for (const row of filteredAndSorted) {
      const lane = classifyStrategySwimlane(row)
      if (lane === 'live') live.push(row)
      else if (lane === 'ready') ready.push(row)
      else if (row.reportProtocol === 'strategy-proto-v1.0') legacy.push(row)
      else research.push(row)
    }

    const blockMap = new Map<string, EnrichedStrategyRow[]>()
    for (const row of research) {
      const code = extractPrimaryBlockCode(row)
      const bucket = blockMap.get(code)
      if (bucket) bucket.push(row)
      else blockMap.set(code, [row])
    }
    const groupedBlocks = Array.from(blockMap.entries())
      .map(([code, rows]) => ({
        code,
        label: formatResearchBlockGroupLabel(code),
        rows,
      }))
      .sort((a, b) => b.rows.length - a.rows.length || a.code.localeCompare(b.code))

    return { liveRows: live, readyRows: ready, researchRows: research, researchByBlock: groupedBlocks, legacyV10Rows: legacy }
  }, [filteredAndSorted])

  const autoExpandResearch =
    searchText.trim().length > 0 ||
    statusFilter !== 'all' ||
    blockFilter !== null ||
    (liveRows.length === 0 && readyRows.length === 0)
  const researchExpanded = researchOpenManual || autoExpandResearch
  const legacyExpanded = legacyV10Open || searchText.trim().length > 0 || blockFilter !== null

  const visibleKeys = useMemo(() => {
    const base = [...liveRows, ...readyRows]
    if (researchExpanded) base.push(...researchRows)
    return base.map((r) => r.group.key)
  }, [liveRows, readyRows, researchExpanded, researchRows])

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

  const renderRailRow = (row: EnrichedStrategyRow) => {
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
          'flex cursor-pointer flex-col gap-1.5 border-b border-border px-3 py-2.5 transition-colors last:border-b-0',
          isSelected
            ? 'border-l-2 border-l-warn bg-warn/[0.08] ring-1 ring-inset ring-warn/30'
            : isCursor
              ? 'bg-elevated/60'
              : 'hover:bg-hover/40',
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
              className="h-3.5 w-3.5 shrink-0 cursor-pointer rounded border-border-strong bg-canvas accent-warn disabled:opacity-40"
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
          <span
            aria-label={`门控进度 ${row.gateProgress.passedCount}/${row.gateProgress.totalCount}`}
            className="shrink-0 font-mono text-xs text-secondary"
          >
            {row.gateProgress.passedCount}/{row.gateProgress.totalCount}
          </span>
        </div>
      </div>
    )
  }

  if (variant === 'rail') {
    return (
      <aside
        aria-label="策略排行榜矩阵"
        className="tb-plate flex flex-col overflow-hidden xl:sticky xl:top-4 xl:max-h-[calc(100vh-108px)]"
      >
        <div className="flex flex-col gap-2 border-b border-border p-3">
          <div className="flex items-center justify-between gap-1.5">
            <span className="inline-flex min-w-0 items-center gap-1.5 text-table font-semibold whitespace-nowrap text-primary">
              <Layers className="h-4 w-4 shrink-0 text-info" aria-hidden="true" />
              <span className="whitespace-nowrap">策略流水线</span>
              <span className="font-mono text-xs whitespace-nowrap text-muted">
                ({filteredAndSorted.length}/{groups.length})
              </span>
            </span>
            <div className="flex shrink-0 items-center gap-1">
              {onOpenFullTable && (
                <button
                  type="button"
                  onClick={onOpenFullTable}
                  title="展开完整 8 列策略排行榜"
                  className="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-border bg-canvas/80 px-2 text-xs whitespace-nowrap text-secondary transition-colors hover:bg-hover hover:text-primary"
                >
                  <Table2 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span>排行表</span>
                </button>
              )}
              {blockFilter && onBlockFilterChange && (
                <button
                  type="button"
                  onClick={() => onBlockFilterChange(null)}
                  className="inline-flex h-7 shrink-0 items-center rounded border border-warn/40 bg-warn/10 px-2 text-xs whitespace-nowrap text-warn hover:bg-warn/20"
                >
                  清除卡点
                </button>
              )}
            </div>
          </div>

          <div className="relative">
            <Search
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
              aria-hidden="true"
            />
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
            <div className="flex items-center justify-between gap-2 rounded-md border border-warn/35 bg-warn/12 px-2.5 py-1 text-xs text-warn">
              <span className="inline-flex items-center gap-1.5">
                <GitCompare className="h-3.5 w-3.5" aria-hidden="true" />
                <span>
                  组合试算 {validOverlayIds.length}/{MAX_STRATEGY_OVERLAY}
                </span>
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

        {/* 3-Swimlane Scrollable Directory */}
        <div className="max-h-[320px] flex-1 overflow-y-auto lg:max-h-none">
          {filteredAndSorted.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs text-muted">
              {groups.length === 0 ? '尚无策略快照' : '当前筛选无匹配策略'}
            </div>
          ) : (
            <div className="flex flex-col">
              {/* Swimlane ①: 实盘运行中 */}
              <div role="region" aria-label="泳道：实盘运行中" className="border-b border-border">
                <div className="sticky top-0 z-20 flex items-center justify-between border-b border-border bg-surface/95 px-3 py-1.5 text-xs font-semibold text-pos">
                  <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>实盘运行中</span>
                  </span>
                  <span className="font-mono">{liveRows.length}</span>
                </div>
                {liveRows.length === 0 ? (
                  <p className="px-3 py-2 text-xs text-muted">暂无已晋升实盘策略</p>
                ) : (
                  liveRows.map(renderRailRow)
                )}
              </div>

              {/* Swimlane ②: 已过硬门控 · 待人工解封 OOS */}
              <div role="region" aria-label="泳道：已过硬门控待人工解封" className="border-b border-border">
                <div className="sticky top-0 z-20 flex items-center justify-between border-b border-border bg-surface/95 px-3 py-1.5 text-xs font-semibold text-warn">
                  <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                    <MessageSquareText className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span>已过硬门控 · 待人工解封 OOS</span>
                  </span>
                  <span className="font-mono">{readyRows.length}</span>
                </div>
                {readyRows.length === 0 ? (
                  <p className="px-3 py-2 text-xs text-muted">暂无待人工解封 OOS 候选</p>
                ) : (
                  readyRows.map(renderRailRow)
                )}
              </div>

              {/* Swimlane ③: 研发淘汰 / 研究池 (collapsed by default, grouped by primary block_code) */}
              {researchRows.length > 0 && (
                <div role="region" aria-label="泳道：研发淘汰与研究池">
                  <button
                    type="button"
                    aria-expanded={researchExpanded}
                    onClick={() => setResearchOpenManual((v) => !v)}
                    className="sticky top-0 z-20 flex w-full items-center justify-between border-b border-border bg-surface/95 px-3 py-2 text-left text-xs font-semibold text-secondary transition-colors hover:bg-hover hover:text-primary"
                  >
                    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
                      {researchExpanded ? (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      )}
                      <FlaskConical className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
                      <span>研发淘汰 / 研究池</span>
                    </span>
                    <span className="font-mono text-muted">{researchRows.length}</span>
                  </button>

                  {researchExpanded && (
                    <div className="relative z-0 divide-y divide-border bg-canvas">
                      {researchByBlock.map((blk) => (
                        <div key={blk.code} data-block-group={blk.code}>
                          <div className="border-b border-border/60 bg-surface/70 px-3 py-1.5 text-xs font-medium text-muted">
                            {blk.label} ({blk.rows.length})
                          </div>
                          {blk.rows.map(renderRailRow)}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Legacy strategy-proto-v1.0 rows collapsed behind clean toggle */}
              {legacyV10Rows.length > 0 && (
                <div role="region" aria-label="旧协议归档策略" className="border-t border-border">
                  <button
                    type="button"
                    aria-expanded={legacyExpanded}
                    onClick={() => setLegacyV10Open((v) => !v)}
                    className="flex w-full items-center justify-between border-b border-border bg-elevated/70 px-3 py-2 text-left text-xs font-medium text-muted hover:bg-hover hover:text-primary"
                  >
                    <span className="inline-flex items-center gap-1.5">
                      {legacyExpanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                      <span>旧协议 v1.0 归档</span>
                    </span>
                    <span className="font-mono">{legacyV10Rows.length}</span>
                  </button>
                  {legacyExpanded && <div className="divide-y divide-border bg-canvas">{legacyV10Rows.map(renderRailRow)}</div>}
                </div>
              )}
            </div>
          )}
        </div>
      </aside>
    )
  }

  const renderTableRows = (rows: readonly EnrichedStrategyRow[]) =>
    rows.map((row) => {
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
            isSelected ? 'border-l-2 border-l-warn bg-elevated/85' : isCursor ? 'bg-hover/70' : 'hover:bg-hover/60',
          )}
        >
          <td className="px-2.5 py-2 text-center" onClick={(e) => e.stopPropagation()}>
            <input
              type="checkbox"
              checked={isChecked}
              disabled={!isChecked && validOverlayIds.length >= MAX_STRATEGY_OVERLAY}
              onChange={() => toggleOverlayId(row.rec.id)}
              aria-label={`叠加对比 ${row.group.key}`}
              className="h-4 w-4 cursor-pointer rounded border-border-strong bg-canvas accent-warn disabled:opacity-40"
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
            <div
              className={cn(
                'font-medium',
                row.cagrBPct == null ? 'text-muted' : row.cagrBPct >= 0 ? 'text-pos' : 'text-neg',
              )}
            >
              {fmtPctVal(row.cagrBPct, 2, true)}
            </div>
            {row.activeCagrPp != null && (
              <div className={cn('text-xs', row.activeCagrPp > 0 ? 'text-pos' : row.activeCagrPp < 0 ? 'text-neg' : 'text-muted')}>
                {fmtPpVal(row.activeCagrPp, 1, true)}
              </div>
            )}
          </td>
          <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap text-primary">
            <div>{fmtFixed(row.totalSharpeB ?? row.sharpeB, 2, true)}</div>
            {row.excessIrB != null && (
              <div className="text-xs text-muted">IR {fmtFixed(row.excessIrB, 2, true)}</div>
            )}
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
                      g.status === 'pass' ? 'bg-pos' : g.status === 'fail' ? 'bg-neg/75' : 'bg-slate-900/[0.10]',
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
    })

  return (
    <div className="flex flex-col gap-3">
      <section aria-label="策略排行榜矩阵" className="tb-plate overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3.5 py-2.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="inline-flex items-center gap-1.5 text-table font-semibold text-primary whitespace-nowrap">
              <Layers className="h-4 w-4 text-info" aria-hidden="true" />
              <span>策略排行榜（3 泳道）</span>
              <StatusBadge tone="neutral">
                {filteredAndSorted.length}/{groups.length}
              </StatusBadge>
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
                <span>
                  组合试算 {validOverlayIds.length}/{MAX_STRATEGY_OVERLAY}
                </span>
                <button
                  type="button"
                  onClick={() => setOverlayIds([])}
                  aria-label="清除叠加选择"
                  className="ml-1 hover:text-primary"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </StatusBadge>
            )}
            {!collapsed && (
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted"
                  aria-hidden="true"
                />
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
              {groups.length === 0
                ? '尚无已保存的声明式量化策略（CLI: tb strategies qualify）'
                : '当前筛选条件下无匹配策略。'}
            </div>
          ) : (
            <div className="max-h-[380px] overflow-auto">
              <table className="w-full border-collapse text-table tabular-nums" aria-label="策略横向指标排行表">
                <thead className="sticky top-0 z-10 border-b border-border bg-surface/95 text-xs text-muted">
                  <tr>
                    <th className="h-9 w-12 px-2.5 text-center font-medium whitespace-nowrap">组合</th>
                    <th className="h-9 px-3 text-left font-medium whitespace-nowrap">策略 / 标的</th>
                    <th className="h-9 px-2.5 text-left font-medium whitespace-nowrap">目标</th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">
                      <SortHeader label="年化 / 超额" active={sortKey === 'cagr_b'} direction={sortDir} onClick={() => toggleSort('cagr_b')} />
                    </th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap">
                      <SortHeader label="总夏普 / IR" active={sortKey === 'sharpe_b'} direction={sortDir} onClick={() => toggleSort('sharpe_b')} />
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
                  {liveRows.length > 0 && (
                    <Fragment>
                      <tr className="border-b border-border bg-pos/[0.08]">
                        <td colSpan={8} className="px-3 py-1.5 text-xs font-semibold text-pos">
                          实盘运行中 ({liveRows.length})
                        </td>
                      </tr>
                      {renderTableRows(liveRows)}
                    </Fragment>
                  )}
                  {readyRows.length > 0 && (
                    <Fragment>
                      <tr className="border-b border-border bg-warn/[0.08]">
                        <td colSpan={8} className="px-3 py-1.5 text-xs font-semibold text-warn">
                          已过硬门控 · 待人工解封 OOS ({readyRows.length})
                        </td>
                      </tr>
                      {renderTableRows(readyRows)}
                    </Fragment>
                  )}
                  {researchRows.length > 0 && (
                    <Fragment>
                      <tr className="border-b border-border bg-elevated/80">
                        <td colSpan={8} className="px-3 py-1.5">
                          <button
                            type="button"
                            aria-expanded={researchExpanded}
                            onClick={() => setResearchOpenManual((v) => !v)}
                            className="inline-flex items-center gap-1.5 text-xs font-semibold text-secondary hover:text-primary"
                          >
                            {researchExpanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                            <span>研发淘汰 / 研究池 ({researchRows.length})</span>
                          </button>
                        </td>
                      </tr>
                      {researchExpanded &&
                        researchByBlock.map((blk) => (
                          <Fragment key={blk.code}>
                            <tr className="border-b border-border/60 bg-canvas/80">
                              <td colSpan={8} className="px-4 py-1 text-xs text-muted">
                                {blk.label} ({blk.rows.length})
                              </td>
                            </tr>
                            {renderTableRows(blk.rows)}
                          </Fragment>
                        ))}
                    </Fragment>
                  )}
                  {legacyV10Rows.length > 0 && (
                    <Fragment>
                      <tr className="border-b border-border bg-elevated/60">
                        <td colSpan={8} className="px-3 py-1.5">
                          <button
                            type="button"
                            aria-expanded={legacyExpanded}
                            onClick={() => setLegacyV10Open((v) => !v)}
                            className="inline-flex items-center gap-1.5 text-xs font-medium text-muted hover:text-primary"
                          >
                            {legacyExpanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                            <span>旧协议 v1.0 归档 ({legacyV10Rows.length})</span>
                          </button>
                        </td>
                      </tr>
                      {legacyExpanded && renderTableRows(legacyV10Rows)}
                    </Fragment>
                  )}
                </tbody>
              </table>
            </div>
          ))}
      </section>

      {controlledOverlayIds === undefined && validOverlayIds.length >= 2 && (
        <StrategyCombinerCard ids={validOverlayIds} rowMap={activeRowMap} onClear={() => setOverlayIds([])} />
      )}
    </div>
  )
}
