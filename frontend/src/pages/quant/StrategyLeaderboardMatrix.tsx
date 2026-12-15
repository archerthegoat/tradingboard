import { useQueries, useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, GitCompare, Layers, Search, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  strategiesCompareQuery,
  type StrategyFamilyFdrSummaryModel,
  type StrategyRecordModel,
  strategyTearsheetQuery,
} from '@/api/queries'
import { CATEGORICAL_8, CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { Segmented, type SegmentedOption, SortHeader } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  fmtFixed,
  fmtPctVal,
  fmtPpVal,
  type ParsedStrategyReport,
  parseStrategyReport,
  readStrategySymbols,
  shortProtocolVersion,
  STRATEGY_OBJECTIVE_META,
  STRATEGY_STATUS_META,
  STRATEGY_VERDICT_META,
  type StrategyGroup,
  type StrategyObjective,
  type StrategyStatus,
} from '@/pages/events/strategyHelpers'
import { computeStrategyGateProgress } from './GateFunnelCard'
import { isFiniteNum } from './v4QuantFormat'

type StrategyStatusFilter = 'all' | StrategyStatus
type StrategyObjectiveFilter = 'all' | StrategyObjective
type MatrixSortKey =
  | 'priority'
  | 'cagr_b'
  | 'active_cagr'
  | 'sharpe_b'
  | 'mdd_b'
  | 'ulcer_b'
  | 'turnover'
  | 'breakeven'
  | 'gates'

type EnrichedRow = {
  group: StrategyGroup
  rec: StrategyRecordModel
  report: ParsedStrategyReport | null
  symbols: string[]
  cagrBPct: number | null
  benchBCagrPct: number | null
  activeCagrPp: number | null
  sharpeB: number | null
  mddBPct: number | null
  ulcerBPct: number | null
  turnoverAnn: number | null
  breakevenMult: number | null
  breakevenUnbounded: boolean
  latestVerdict: string | null
  reportProtocol: string | null
  isLegacyProtocol: boolean
  legacyVersionTag: string | null
  gateProgress: ReturnType<typeof computeStrategyGateProgress>
}

const MAX_OVERLAY = 4

const OVERLAY_MODE_OPTIONS: readonly SegmentedOption<'equity' | 'drawdown'>[] = [
  { value: 'equity', label: '归一化净值 (1.00×)' },
  { value: 'drawdown', label: '水下回撤 (%)' },
]

const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [
  { value: 'normal', label: 'Linear' },
  { value: 'log', label: 'Log' },
]

const CORR_BASIS_OPTIONS: readonly SegmentedOption<'total' | 'active'>[] = [
  { value: 'total', label: '总收益相关性' },
  { value: 'active', label: '主动收益相关性' },
]

/**
 * Full-width collapsible, sortable Strategy Leaderboard Matrix with 8-segment gate progress bar
 * and inline 2–4 strategy multi-curve overlay card (`GET /api/strategies/compare` + tearsheet fallback).
 */
export function StrategyLeaderboardMatrix({
  groups,
  families,
  protocolVersion,
  selectedGroupKey,
  onSelectStrategy,
}: {
  groups: StrategyGroup[]
  families: StrategyFamilyFdrSummaryModel[]
  protocolVersion?: string
  selectedGroupKey: string | null
  onSelectStrategy: (key: string) => void
}) {
  const { openQuickFact } = useQuickFact()

  const [collapsed, setCollapsed] = useState(false)
  const [statusFilter, setStatusFilter] = useState<StrategyStatusFilter>('all')
  const [objectiveFilter, setObjectiveFilter] = useState<StrategyObjectiveFilter>('all')
  const [searchText, setSearchText] = useState('')
  const [sortKey, setSortKey] = useState<MatrixSortKey>('priority')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')
  const [overlayIds, setOverlayIds] = useState<number[]>([])

  const familyMap = useMemo(
    () => new Map(families.map((f) => [f.hypothesis_family, f])),
    [families],
  )

  const statusCounts = useMemo(() => {
    let promoted = 0
    let backtested = 0
    let draft = 0
    let unpublished = 0
    for (const g of groups) {
      const rec = g.promotedVersion ?? g.latest
      if (rec.status === 'promoted') promoted += 1
      else if (rec.status === 'backtested') backtested += 1
      else if (rec.status === 'draft') draft += 1
      else if (rec.status === 'unpublished') unpublished += 1
    }
    return { all: groups.length, promoted, backtested, draft, unpublished }
  }, [groups])

  const enrichedRows = useMemo<EnrichedRow[]>(() => {
    return groups.map((group) => {
      const rec = group.promotedVersion ?? group.latest
      const trialReport = parseStrategyReport(rec.latest_trial?.report)
      const fallbackReport = parseStrategyReport(rec.latest_report)
      const report = trialReport ?? fallbackReport
      const fdr = rec.hypothesis_family ? (familyMap.get(rec.hypothesis_family) ?? null) : null
      const cagrBPct =
        report?.reality_gap_dev?.compounded.cagr_b != null
          ? report.reality_gap_dev.compounded.cagr_b * 100
          : null
      const benchBCagrPct = report?.dev_benchmark?.cagr_b_stage_b_pct ?? null
      const activeCagrPp =
        cagrBPct != null && benchBCagrPct != null ? cagrBPct - benchBCagrPct : null
      const sharpeB = report?.dev_hac_stage_b?.sr_ann ?? null
      const rawMddFrac =
        report?.mdd_strat_dev_stage_b_frac ?? fallbackReport?.mdd_strat_dev_stage_b_frac ?? null
      const mddBPct = rawMddFrac != null ? rawMddFrac * 100 : null
      const ulcerBPct =
        report?.dev_benchmark?.ulcer_b_stage_b_pct != null &&
        report.delta_ulcer_dev_stage_b_pct != null
          ? report.dev_benchmark.ulcer_b_stage_b_pct - report.delta_ulcer_dev_stage_b_pct
          : null
      const turnoverAnn = report?.reality_gap_dev?.annualized_turnover ?? (report ? report.dev_turn_ann : null)
      const breakevenUnbounded = report?.breakeven_linear?.status === 'unbounded_non_positive_net_cost'
      const breakevenMult =
        report?.breakeven_drawdown?.lower_bound_multiplier ??
        report?.breakeven_linear?.multiplier ??
        null
      const latestVerdict = rec.latest_trial?.verdict ?? report?.verdict ?? null
      const reportProtocol = rec.latest_trial?.protocol_version ?? report?.protocol_version ?? null
      const isLegacyProtocol = Boolean(
        report &&
          ((rec.latest_trial == null && rec.status !== 'draft') ||
            (protocolVersion != null && reportProtocol != null && reportProtocol !== protocolVersion)),
      )
      const legacyVersionTag = shortProtocolVersion(reportProtocol)

      return {
        group,
        rec,
        report,
        symbols: readStrategySymbols(rec),
        cagrBPct,
        benchBCagrPct,
        activeCagrPp,
        sharpeB,
        mddBPct,
        ulcerBPct,
        turnoverAnn,
        breakevenMult,
        breakevenUnbounded,
        latestVerdict,
        reportProtocol,
        isLegacyProtocol,
        legacyVersionTag,
        gateProgress: computeStrategyGateProgress(rec, report, fdr),
      }
    })
  }, [familyMap, groups, protocolVersion])

  const filteredAndSorted = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    const filtered = enrichedRows.filter((row) => {
      if (statusFilter !== 'all' && row.rec.status !== statusFilter) return false
      if (objectiveFilter !== 'all' && row.rec.objective_enum !== objectiveFilter) return false
      if (q) {
        const hay = `${row.group.key} ${row.group.name} ${row.symbols.join(' ')}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })

    if (sortKey === 'priority') return filtered

    const dir = sortDir === 'desc' ? -1 : 1
    const valOf = (row: EnrichedRow): number | null => {
      switch (sortKey) {
        case 'cagr_b':
          return row.cagrBPct
        case 'active_cagr':
          return row.activeCagrPp
        case 'sharpe_b':
          return row.sharpeB
        case 'mdd_b':
          // Smaller drawdown magnitude is better when sorting desc? Show actual negative value so desc = shallower DD.
          return row.mddBPct != null ? -Math.abs(row.mddBPct) : null
        case 'ulcer_b':
          return row.ulcerBPct != null ? -Math.abs(row.ulcerBPct) : null
        case 'turnover':
          return row.turnoverAnn
        case 'breakeven':
          return row.breakevenUnbounded ? 999 : row.breakevenMult
        case 'gates':
          return row.gateProgress.passedCount
        default:
          return null
      }
    }

    return [...filtered].sort((a, b) => {
      const va = valOf(a)
      const vb = valOf(b)
      if (va == null && vb == null) return a.group.key.localeCompare(b.group.key)
      if (va == null) return 1
      if (vb == null) return -1
      if (va === vb) return a.group.key.localeCompare(b.group.key)
      return (va - vb) * dir
    })
  }, [enrichedRows, objectiveFilter, searchText, sortDir, sortKey, statusFilter])

  const toggleSort = (key: MatrixSortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
    } else {
      setSortKey(key)
      setSortDir('desc')
    }
  }

  const toggleOverlayId = (id: number) => {
    setOverlayIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id)
      if (prev.length >= MAX_OVERLAY) return prev
      return [...prev, id]
    })
  }

  const activeRowMap = useMemo(() => new Map(enrichedRows.map((r) => [r.rec.id, r])), [enrichedRows])
  const validOverlayIds = useMemo(
    () => overlayIds.filter((id) => activeRowMap.has(id)),
    [activeRowMap, overlayIds],
  )

  const selectedRow = enrichedRows.find((r) => r.group.key === selectedGroupKey) ?? null

  const statusFilterOptions: ReadonlyArray<{ value: StrategyStatusFilter; label: string }> = [
    { value: 'all', label: `全部 ${statusCounts.all}` },
    { value: 'promoted', label: `晋升 ${statusCounts.promoted}` },
    { value: 'backtested', label: `已验 ${statusCounts.backtested}` },
    { value: 'draft', label: `草稿 ${statusCounts.draft}` },
    ...(statusCounts.unpublished > 0 || statusFilter === 'unpublished'
      ? [{ value: 'unpublished' as const, label: `已撤下 ${statusCounts.unpublished}` }]
      : []),
  ]

  return (
    <div className="flex flex-col gap-3">
      <section
        aria-label="策略排行榜矩阵"
        className="flex flex-col overflow-hidden rounded-lg border border-border bg-surface text-xs"
      >
        {/* Top Filter & Collapse Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 font-semibold text-foreground whitespace-nowrap">
              <Layers className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>策略排行榜矩阵</span>
              <span className="rounded border border-border bg-surface px-1.5 py-0 font-mono text-[10px] font-normal text-muted-foreground tabular-nums">
                {filteredAndSorted.length}/{groups.length}
              </span>
            </span>

            {collapsed && selectedRow && (
              <span className="inline-flex items-center gap-1.5 rounded border border-border-strong bg-elevated px-2 py-0.5 text-[11px] text-foreground tabular-nums">
                <span className="font-medium">{selectedRow.group.name}</span>
                <span className="font-mono text-[10px] text-muted-foreground">{selectedRow.group.key}</span>
                <span className="font-mono text-[10px] text-info">
                  {selectedRow.gateProgress.passedCount}/{selectedRow.gateProgress.totalCount} 门控
                </span>
              </span>
            )}

            {!collapsed && (
              <>
                <div className="flex flex-wrap gap-1" role="group" aria-label="策略状态筛选">
                  {statusFilterOptions.map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setStatusFilter(opt.value)}
                      className={cn(
                        'rounded border px-2 py-0.5 text-[11px] whitespace-nowrap transition-colors tabular-nums',
                        statusFilter === opt.value
                          ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                          : 'border-border bg-surface text-muted-foreground hover:bg-hover hover:text-foreground',
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>

                <div className="flex flex-wrap gap-1" role="group" aria-label="主目标筛选">
                  {(
                    [
                      { value: 'all', label: '全部目标' },
                      { value: 'risk_adjusted', label: '风险调整' },
                      { value: 'drawdown', label: '控回撤' },
                      { value: 'dip_buy', label: '抄底投放' },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => setObjectiveFilter(opt.value)}
                      className={cn(
                        'rounded border px-1.5 py-0.5 text-[10px] transition-colors',
                        objectiveFilter === opt.value
                          ? 'border-sky-400/50 bg-sky-500/15 font-medium text-sky-200'
                          : 'border-border bg-surface text-muted-foreground hover:bg-hover hover:text-foreground',
                      )}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {validOverlayIds.length > 0 && (
              <span className="inline-flex items-center gap-1 rounded border border-sky-500/30 bg-sky-500/14 px-2 py-0.5 font-mono text-[10px] text-sky-300 tabular-nums">
                <GitCompare className="h-3 w-3" aria-hidden="true" />
                <span>叠加对比 {validOverlayIds.length}/{MAX_OVERLAY}</span>
                <button
                  type="button"
                  onClick={() => setOverlayIds([])}
                  aria-label="清除叠加选择"
                  className="ml-0.5 rounded hover:text-foreground"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            )}
            {!collapsed && (
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
                  aria-hidden="true"
                />
                <input
                  type="text"
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  placeholder="筛选策略 Key、名称或标的…"
                  aria-label="筛选策略"
                  className="h-7 w-48 rounded-md border border-border-strong bg-inset pr-2 pl-7 text-xs text-foreground placeholder:text-muted-foreground outline-none focus:border-sky-400/60"
                />
              </div>
            )}
            <button
              type="button"
              onClick={() => setCollapsed((v) => !v)}
              aria-expanded={!collapsed}
              className="inline-flex h-7 items-center gap-1 rounded border border-border-strong bg-surface px-2 text-[11px] text-muted-foreground transition-colors hover:bg-hover hover:text-foreground"
            >
              <span>{collapsed ? '展开矩阵' : '收起矩阵'}</span>
              {collapsed ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          </div>
        </div>

        {/* Sortable Matrix Body */}
        {!collapsed && (
          filteredAndSorted.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs text-muted-foreground">
              {groups.length === 0 ? (
                <div className="space-y-1">
                  <p>尚无已保存的声明式量化策略。</p>
                  <p className="font-mono text-[10px]">CLI: tb strategies create / explore</p>
                </div>
              ) : (
                <p>当前筛选条件下无匹配策略。</p>
              )}
            </div>
          ) : (
            <div className="max-h-[300px] overflow-auto">
              <table className="w-full border-collapse text-xs tabular-nums" aria-label="策略横向指标排行表">
                <thead className="sticky top-0 z-10 border-b border-border bg-inset text-[10px] text-muted-foreground">
                  <tr>
                    <th className="w-10 px-2 py-1.5 text-center font-normal whitespace-nowrap" title="勾选 2–4 个策略进行净值叠加对比">
                      叠加
                    </th>
                    <th className="px-2.5 py-1.5 text-left font-normal whitespace-nowrap">策略 / 标的</th>
                    <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">目标</th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="CAGR (B)"
                        active={sortKey === 'cagr_b'}
                        direction={sortDir}
                        onClick={() => toggleSort('cagr_b')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="vs Bench B"
                        active={sortKey === 'active_cagr'}
                        direction={sortDir}
                        onClick={() => toggleSort('active_cagr')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="HAC Sharpe (B)"
                        active={sortKey === 'sharpe_b'}
                        direction={sortDir}
                        onClick={() => toggleSort('sharpe_b')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="MaxDD (B)"
                        active={sortKey === 'mdd_b'}
                        direction={sortDir}
                        onClick={() => toggleSort('mdd_b')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="Ulcer"
                        active={sortKey === 'ulcer_b'}
                        direction={sortDir}
                        onClick={() => toggleSort('ulcer_b')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="换手/yr"
                        active={sortKey === 'turnover'}
                        direction={sortDir}
                        onClick={() => toggleSort('turnover')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-right font-normal whitespace-nowrap">
                      <SortHeader
                        label="保本 m*"
                        active={sortKey === 'breakeven'}
                        direction={sortDir}
                        onClick={() => toggleSort('breakeven')}
                      />
                    </th>
                    <th className="px-2 py-1.5 text-left font-normal whitespace-nowrap">
                      <SortHeader
                        label="门控进度"
                        active={sortKey === 'gates'}
                        direction={sortDir}
                        onClick={() => toggleSort('gates')}
                        align="left"
                      />
                    </th>
                    <th className="px-2.5 py-1.5 text-right font-normal whitespace-nowrap">裁决</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAndSorted.map((row) => {
                    const isSelected = selectedGroupKey === row.group.key
                    const isChecked = validOverlayIds.includes(row.rec.id)
                    const checkDisabled = !isChecked && validOverlayIds.length >= MAX_OVERLAY
                    const stMeta = STRATEGY_STATUS_META[row.rec.status]
                    const objMeta = STRATEGY_OBJECTIVE_META[row.rec.objective_enum]

                    return (
                      <tr
                        key={row.group.key}
                        aria-selected={isSelected}
                        onClick={() => onSelectStrategy(row.group.key)}
                        className={cn(
                          'cursor-pointer border-b border-border transition-colors last:border-b-0',
                          isSelected ? 'bg-hover ring-1 ring-inset ring-sky-400/30' : 'hover:bg-hover/60',
                        )}
                      >
                        <td
                          className="px-2 py-1.5 text-center"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="checkbox"
                            checked={isChecked}
                            disabled={checkDisabled}
                            onChange={() => toggleOverlayId(row.rec.id)}
                            aria-label={`叠加对比 ${row.group.key}`}
                            className="h-3.5 w-3.5 cursor-pointer rounded border-border-strong bg-inset accent-sky-400 disabled:cursor-not-allowed disabled:opacity-40"
                          />
                        </td>
                        <td className="max-w-[260px] px-2.5 py-1.5">
                          <div className="flex items-center gap-1.5">
                            <span aria-hidden="true" className={cn('h-2 w-2 shrink-0 rounded-full', stMeta.dot)} />
                            <button
                              type="button"
                              aria-label={`${row.group.name} (${row.group.key})`}
                              onClick={(e) => {
                                e.stopPropagation()
                                onSelectStrategy(row.group.key)
                              }}
                              aria-current={isSelected ? 'true' : undefined}
                              className="truncate text-left font-semibold text-foreground hover:text-sky-300"
                            >
                              {row.group.name}
                            </button>
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1 pl-3.5">
                            <span className="font-mono text-[10px] text-muted-foreground">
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
                                title={`打开 ${sym} 标的速览`}
                                className="rounded border border-border bg-inset px-1 py-0 font-mono text-[9px] text-slate-300 transition-colors hover:border-sky-400/50 hover:text-sky-300"
                              >
                                {sym}
                              </button>
                            ))}
                            {row.symbols.length > 3 && (
                              <span className="font-mono text-[9px] text-muted-foreground">
                                +{row.symbols.length - 3}
                              </span>
                            )}
                            {row.rec.survivorship_unverified && (
                              <span className="rounded border border-amber-500/28 bg-amber-500/14 px-1 py-0 text-[9px] text-amber-300">
                                幸存者未验
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', objMeta.chip)}>
                            {objMeta.shortLabel}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          <span
                            className={cn(
                              'font-medium',
                              row.cagrBPct == null
                                ? 'text-muted-foreground'
                                : row.cagrBPct >= 0
                                  ? 'text-pos'
                                  : 'text-neg',
                            )}
                          >
                            {fmtPctVal(row.cagrBPct, 2, true)}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          <span
                            className={cn(
                              row.activeCagrPp == null
                                ? 'text-muted-foreground'
                                : row.activeCagrPp > 0
                                  ? 'text-pos'
                                  : row.activeCagrPp < 0
                                    ? 'text-neg'
                                    : 'text-foreground',
                            )}
                          >
                            {fmtPpVal(row.activeCagrPp, 2, true)}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono text-foreground whitespace-nowrap">
                          {fmtFixed(row.sharpeB, 2, true)}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          {row.mddBPct != null ? (
                            <span className="text-neg">-{row.mddBPct.toFixed(1)}%</span>
                          ) : row.isLegacyProtocol ? (
                            <span
                              className="text-muted-foreground"
                              title="旧协议报告未记录全 Dev Stage B 最大回撤，待在当前协议下重验补齐"
                            >
                              —
                            </span>
                          ) : (
                            <span className="text-muted-foreground">—</span>
                          )}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                          {fmtPctVal(row.ulcerBPct, 2)}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono text-muted-foreground whitespace-nowrap">
                          {row.turnoverAnn != null ? `${row.turnoverAnn.toFixed(2)}×` : '—'}
                        </td>
                        <td className="px-2 py-1.5 text-right font-mono whitespace-nowrap">
                          {row.breakevenUnbounded ? (
                            <span className="text-pos">+∞</span>
                          ) : row.breakevenMult != null ? (
                            <span className={row.breakevenMult >= 2 ? 'text-pos' : 'text-neg'}>
                              {row.breakevenMult.toFixed(2)}×
                            </span>
                          ) : (
                            <span className="text-muted-foreground">—</span>
                          )}
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap">
                          <div className="flex items-center gap-1.5">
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
                                    g.status === 'pass'
                                      ? 'bg-emerald-400'
                                      : g.status === 'fail'
                                        ? 'bg-rose-400/80'
                                        : 'bg-elevated',
                                  )}
                                />
                              ))}
                            </div>
                            <span className="font-mono text-[10px] text-muted-foreground">
                              {row.gateProgress.passedCount}/{row.gateProgress.totalCount}
                            </span>
                          </div>
                        </td>
                        <td className="px-2.5 py-1.5 text-right whitespace-nowrap">
                          {row.rec.promotable_trial_id != null ? (
                            <span className="rounded border border-emerald-500/25 bg-emerald-500/12 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                              PROMO
                            </span>
                          ) : row.latestVerdict ? (
                            <span className="inline-flex items-center justify-end gap-1">
                              <span
                                className={cn(
                                  'rounded px-1.5 py-0.5 text-[10px] font-medium',
                                  STRATEGY_VERDICT_META[row.latestVerdict]?.chip ??
                                    'border border-border bg-elevated text-slate-300',
                                )}
                              >
                                {row.latestVerdict.toUpperCase()}
                              </span>
                              {row.isLegacyProtocol && (
                                <span
                                  title={`该裁决来自旧协议 ${row.reportProtocol ?? '历史版本'}，需在当前协议${protocolVersion ? `（${protocolVersion}）` : ''}下重新探索入账`}
                                  className="rounded border border-amber-500/25 bg-amber-500/10 px-1 py-0.5 font-mono text-[9px] font-normal text-amber-300/90"
                                >
                                  {row.legacyVersionTag ? `${row.legacyVersionTag} 待重验` : '待重验'}
                                </span>
                              )}
                            </span>
                          ) : (
                            <span className="text-[10px] text-muted-foreground">未试验</span>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )
        )}
      </section>

      {/* Inline 2–4 Strategy Multi-Curve Overlay Comparison Card */}
      {validOverlayIds.length >= 2 && (
        <MultiStrategyOverlayCard
          ids={validOverlayIds}
          rowMap={activeRowMap}
          onClear={() => setOverlayIds([])}
        />
      )}
    </div>
  )
}

function MultiStrategyOverlayCard({
  ids,
  rowMap,
  onClear,
}: {
  ids: number[]
  rowMap: Map<number, EnrichedRow>
  onClear: () => void
}) {
  const [chartMode, setChartMode] = useState<'equity' | 'drawdown'>('equity')
  const [scaleMode, setScaleMode] = useState<'normal' | 'log'>('normal')
  const [corrBasis, setCorrBasis] = useState<'total' | 'active'>('total')

  const compareQuery = useQuery({
    ...strategiesCompareQuery(ids, 'dev_only'),
    enabled: ids.length >= 2,
  })

  // Graceful fallback to parallel GET /tearsheet queries if /compare returns 404/null.
  const fallbackNeeded = !compareQuery.isPending && !compareQuery.data
  const fallbackQueries = useQueries({
    queries: ids.map((id) => ({
      ...strategyTearsheetQuery(id, 'dev_only', 'daily'),
      enabled: fallbackNeeded,
    })),
  })

  const { chartSeries, compareItems, commonRangeLabel, corrMatrix } = useMemo(() => {
    const cmp = compareQuery.data
    if (cmp && cmp.dates.length > 1 && cmp.items.length >= 2) {
      const builtSeries: ChartSeriesConfig[] = cmp.items.map((item, idx) => {
        const vals = chartMode === 'equity' ? item.normalized_equity_b : item.underwater_dd_b
        const rawPts = cmp.dates
          .map((d, i) => ({ time: d, value: vals[i] }))
          .filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
        const maxAbs = chartMode === 'drawdown' ? rawPts.reduce((acc, p) => Math.max(acc, Math.abs(p.value)), 0) : 0
        const ddScale = chartMode === 'drawdown' && maxAbs > 0 && maxAbs <= 1.0001 ? 100 : 1
        const pts = ddScale === 1 ? rawPts : rawPts.map((p) => ({ time: p.time, value: p.value * 100 }))
        return {
          id: `cmp-${item.strategy_id}`,
          label: `${item.strategy_key} v${item.version}`,
          kind: 'line',
          color: CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info,
          lineWidth: 2,
          data: pts,
          formatValue: (v) => (chartMode === 'equity' ? `${v.toFixed(2)}×` : `${v.toFixed(1)}%`),
        }
      })
      return {
        chartSeries: builtSeries,
        compareItems: cmp.items,
        commonRangeLabel:
          cmp.common_start && cmp.common_end
            ? `${cmp.common_start} ~ ${cmp.common_end}（${cmp.n_common_sessions} 日重叠）`
            : `${cmp.dates.length} 日`,
        corrMatrix: cmp.correlation_matrix,
      }
    }

    // Fallback: compute common overlap window from parallel tearsheets
    const loaded = fallbackQueries
      .map((q) => q.data)
      .filter((d): d is NonNullable<typeof d> => d != null && d.series.dates.length > 1)
    if (loaded.length < 2) {
      const staticItems = ids
        .map((id) => rowMap.get(id))
        .filter((r): r is EnrichedRow => r != null)
        .map((r) => ({
          strategy_id: r.rec.id,
          strategy_key: r.group.key,
          version: r.rec.version,
          objective_enum: r.rec.objective_enum,
          normalized_equity_b: [] as Array<number | null>,
          underwater_dd_b: [] as Array<number | null>,
          cagr_b_pct: r.cagrBPct,
          bench_b_cagr_pct: r.benchBCagrPct,
          active_cagr_pp: r.activeCagrPp,
          hac_sharpe_b: r.sharpeB,
          mdd_b_pct: r.mddBPct,
          ulcer_b_pct: r.ulcerBPct,
          annualized_turnover: r.turnoverAnn,
        }))
      return { chartSeries: [] as ChartSeriesConfig[], compareItems: staticItems, commonRangeLabel: null, corrMatrix: null }
    }

    let commonDates = new Set(loaded[0]!.series.dates)
    for (let i = 1; i < loaded.length; i += 1) {
      const nextSet = new Set(loaded[i]!.series.dates)
      commonDates = new Set([...commonDates].filter((d) => nextSet.has(d)))
    }
    const sortedDates = [...commonDates].sort()
    const builtSeries: ChartSeriesConfig[] = loaded.map((ts, idx) => {
      const dateIdx = new Map(ts.series.dates.map((d, i) => [d, i]))
      const firstIdx = sortedDates.length > 0 ? dateIdx.get(sortedDates[0]!) : undefined
      const baseEq = firstIdx != null ? ts.series.equity_b[firstIdx] : null
      const denom = isFiniteNum(baseEq) && baseEq > 0 ? baseEq : 1
      const rawPts = sortedDates
        .map((d) => {
          const i = dateIdx.get(d)
          if (i == null) return null
          const raw = chartMode === 'equity' ? ts.series.equity_b[i] : ts.series.underwater_dd_b[i]
          if (!isFiniteNum(raw)) return null
          return { time: d, value: chartMode === 'equity' ? raw / denom : raw }
        })
        .filter((p): p is { time: string; value: number } => p != null)
      const maxAbs = chartMode === 'drawdown' ? rawPts.reduce((acc, p) => Math.max(acc, Math.abs(p.value)), 0) : 0
      const ddScale = chartMode === 'drawdown' && maxAbs > 0 && maxAbs <= 1.0001 ? 100 : 1
      const pts = ddScale === 1 ? rawPts : rawPts.map((p) => ({ time: p.time, value: p.value * 100 }))
      return {
        id: `fb-${ts.strategy_id}`,
        label: `${ts.strategy_key} v${ts.version}`,
        kind: 'line',
        color: CATEGORICAL_8[idx % CATEGORICAL_8.length] ?? CHART_COLORS.info,
        lineWidth: 2,
        data: pts,
        formatValue: (v) => (chartMode === 'equity' ? `${v.toFixed(2)}×` : `${v.toFixed(1)}%`),
      }
    })

    const staticItems = ids
      .map((id) => rowMap.get(id))
      .filter((r): r is EnrichedRow => r != null)
      .map((r) => ({
        strategy_id: r.rec.id,
        strategy_key: r.group.key,
        version: r.rec.version,
        objective_enum: r.rec.objective_enum,
        normalized_equity_b: [] as Array<number | null>,
        underwater_dd_b: [] as Array<number | null>,
        cagr_b_pct: r.cagrBPct,
        bench_b_cagr_pct: r.benchBCagrPct,
        active_cagr_pp: r.activeCagrPp,
        hac_sharpe_b: r.sharpeB,
        mdd_b_pct: r.mddBPct,
        ulcer_b_pct: r.ulcerBPct,
        annualized_turnover: r.turnoverAnn,
      }))

    return {
      chartSeries: builtSeries,
      compareItems: staticItems,
      commonRangeLabel:
        sortedDates.length > 0
          ? `${sortedDates[0]} ~ ${sortedDates[sortedDates.length - 1]}（${sortedDates.length} 日重叠）`
          : null,
      corrMatrix: null,
    }
  }, [chartMode, compareQuery.data, fallbackQueries, ids, rowMap])

  const isLoading = compareQuery.isPending || (fallbackNeeded && fallbackQueries.some((q) => q.isPending))

  return (
    <section
      aria-label="多策略净值叠加对比"
      className="flex flex-col gap-2.5 rounded-lg border border-sky-500/30 bg-surface p-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2">
        <div className="flex flex-wrap items-center gap-2">
          <GitCompare className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="font-semibold text-foreground">
            多策略叠加对比（{ids.length} 策略 · Dev 同区间归一化 1.00×）
          </h3>
          {commonRangeLabel && (
            <span className="rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums">
              {commonRangeLabel}
            </span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            ariaLabel="叠加对比曲线模式"
            value={chartMode}
            options={OVERLAY_MODE_OPTIONS}
            onChange={setChartMode}
            size="xs"
          />
          {chartMode === 'equity' && (
            <Segmented
              ariaLabel="叠加对比坐标轴尺度"
              value={scaleMode}
              options={SCALE_OPTIONS}
              onChange={setScaleMode}
              size="xs"
            />
          )}
          <button
            type="button"
            onClick={onClear}
            className="inline-flex h-6 items-center gap-1 rounded border border-border-strong bg-inset px-2 text-[11px] text-muted-foreground hover:bg-hover hover:text-foreground"
          >
            <X className="h-3 w-3" aria-hidden="true" />
            <span>关闭对比</span>
          </button>
        </div>
      </div>

      {isLoading ? (
        <div className="h-[240px] animate-pulse rounded-md border border-border bg-inset" />
      ) : (
        <LightweightChartWrapper
          series={chartSeries}
          height={240}
          priceScaleMode={chartMode === 'equity' ? scaleMode : 'normal'}
          priceLines={
            chartMode === 'equity'
              ? [{ price: 1.0, color: CHART_COLORS.gridStrong, title: '1.00×' }]
              : [{ price: 0, color: CHART_COLORS.gridStrong, title: '0%' }]
          }
          emptyMessage="暂无足够重叠历史净值序列进行多策略叠加对比"
          testId="multi-strategy-overlay-chart"
        />
      )}

      {/* Side-by-Side Metric Diff Table + Optional Correlation Matrix */}
      <div className={cn('grid gap-3', corrMatrix ? 'xl:grid-cols-12' : '')}>
        <div className={cn('overflow-x-auto rounded-md border border-border bg-inset/60', corrMatrix ? 'xl:col-span-8' : '')}>
          <table className="w-full text-[11px] tabular-nums">
            <thead className="border-b border-border bg-inset text-[10px] text-muted-foreground">
              <tr>
                <th className="px-2.5 py-1.5 text-left font-normal">策略</th>
                <th className="px-2 py-1.5 text-right font-normal">CAGR (B)</th>
                <th className="px-2 py-1.5 text-right font-normal">Bench B</th>
                <th className="px-2 py-1.5 text-right font-normal">主动超额</th>
                <th className="px-2 py-1.5 text-right font-normal">HAC Sharpe</th>
                <th className="px-2 py-1.5 text-right font-normal">MaxDD</th>
                <th className="px-2 py-1.5 text-right font-normal">Ulcer</th>
                <th className="px-2.5 py-1.5 text-right font-normal">换手/yr</th>
              </tr>
            </thead>
            <tbody>
              {compareItems.map((item, idx) => (
                <tr key={item.strategy_id} className="border-b border-border last:border-b-0">
                  <td className="px-2.5 py-1.5 font-mono font-medium text-foreground whitespace-nowrap">
                    <span className="inline-flex items-center gap-1.5">
                      <span
                        aria-hidden="true"
                        className="inline-block h-2 w-2 rounded-full"
                        style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }}
                      />
                      <span>
                        {item.strategy_key} v{item.version}
                      </span>
                    </span>
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono',
                      item.cagr_b_pct == null
                        ? 'text-muted-foreground'
                        : item.cagr_b_pct >= 0
                          ? 'text-pos'
                          : 'text-neg',
                    )}
                  >
                    {fmtPctVal(item.cagr_b_pct, 2, true)}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">
                    {fmtPctVal(item.bench_b_cagr_pct, 2, true)}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono font-medium',
                      item.active_cagr_pp == null
                        ? 'text-muted-foreground'
                        : item.active_cagr_pp >= 0
                          ? 'text-pos'
                          : 'text-neg',
                    )}
                  >
                    {fmtPpVal(item.active_cagr_pp, 2, true)}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-foreground">
                    {fmtFixed(item.hac_sharpe_b, 2, true)}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-neg">
                    {item.mdd_b_pct != null ? `-${Math.abs(item.mdd_b_pct).toFixed(1)}%` : '—'}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-muted-foreground">
                    {fmtPctVal(item.ulcer_b_pct, 2)}
                  </td>
                  <td className="px-2.5 py-1.5 text-right font-mono text-muted-foreground">
                    {isFiniteNum(item.annualized_turnover) ? `${item.annualized_turnover.toFixed(2)}×` : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {corrMatrix && corrMatrix.labels.length >= 2 && (
          <div className="flex flex-col gap-1.5 rounded-md border border-border bg-inset/60 p-2 xl:col-span-4">
            <div className="flex items-center justify-between gap-2">
              <span className="text-[11px] font-medium text-foreground">收益相关性矩阵</span>
              <Segmented
                ariaLabel="相关性矩阵口径"
                value={corrBasis}
                options={CORR_BASIS_OPTIONS}
                onChange={setCorrBasis}
                size="xs"
              />
            </div>
            <div className="overflow-x-auto">
              <table className="w-full border-separate border-spacing-1 text-[10px] font-mono tabular-nums">
                <thead>
                  <tr className="text-muted-foreground">
                    <th className="px-1 py-0.5 text-left font-normal" />
                    {corrMatrix.labels.map((lbl) => (
                      <th key={lbl} className="max-w-[72px] truncate px-1 py-0.5 text-center font-normal" title={lbl}>
                        {lbl}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {corrMatrix.labels.map((rowLbl, rIdx) => {
                    const mat =
                      corrBasis === 'total' ? corrMatrix.total_return_corr : corrMatrix.active_return_corr
                    return (
                      <tr key={rowLbl}>
                        <th
                          scope="row"
                          className="max-w-[80px] truncate px-1 py-0.5 text-left font-normal text-muted-foreground"
                          title={rowLbl}
                        >
                          {rowLbl}
                        </th>
                        {corrMatrix.labels.map((colLbl, cIdx) => {
                          const rho = mat[rIdx]?.[cIdx] ?? null
                          const style = darkCorrCellStyle(rho, rIdx === cIdx)
                          return (
                            <td
                              key={`${rowLbl}-${colLbl}`}
                              style={style}
                              className="rounded px-1.5 py-1 text-center font-medium"
                            >
                              {isFiniteNum(rho) ? rho.toFixed(2) : '—'}
                            </td>
                          )
                        })}
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
