import { useQueries, useQuery } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, GitCompare, Layers, Search, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import { strategiesCompareQuery, type StrategyFamilyFdrSummaryModel, type StrategyRecordModel, strategyTearsheetQuery } from '@/api/queries'
import { CATEGORICAL_8, CHART_COLORS, darkCorrCellStyle } from '@/components/charts/chartTheme'
import { type ChartSeriesConfig, LightweightChartWrapper } from '@/components/charts/LightweightChartWrapper'
import { Segmented, type SegmentedOption, SortHeader, StatusBadge } from '@/components/Primitives'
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
} from './quantHelpers'
import { computeStrategyGateProgress } from './StrategyGateFunnel'
import { isFiniteNum } from './v4QuantFormat'

type MatrixSortKey = 'priority' | 'cagr_b' | 'sharpe_b' | 'mdd_b' | 'gates'

type EnrichedRow = {
  group: StrategyGroup
  rec: StrategyRecordModel
  report: ParsedStrategyReport | null
  symbols: string[]
  cagrBPct: number | null
  activeCagrPp: number | null
  sharpeB: number | null
  mddBPct: number | null
  latestVerdict: string | null
  reportProtocol: string | null
  isLegacyProtocol: boolean
  legacyVersionTag: string | null
  gateProgress: ReturnType<typeof computeStrategyGateProgress>
}

const MAX_OVERLAY = 4
const OVERLAY_OPTIONS: readonly SegmentedOption<'equity' | 'drawdown'>[] = [
  { value: 'equity', label: '归一化净值 (1.00×)' },
  { value: 'drawdown', label: '水下回撤 (%)' },
]
const SCALE_OPTIONS: readonly SegmentedOption<'normal' | 'log'>[] = [
  { value: 'normal', label: 'Linear' },
  { value: 'log', label: 'Log' },
]
const CORR_OPTIONS: readonly SegmentedOption<'total' | 'active'>[] = [
  { value: 'total', label: '总收益相关性' },
  { value: 'active', label: '主动收益相关性' },
]

/** Compact 8-column Strategy Leaderboard + Collapsible Focus Switcher + 2–4 Strategy Multi-Curve Overlay. */
export function StrategyDirectory({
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
  const [statusFilter, setStatusFilter] = useState<'all' | StrategyStatus>('all')
  const [objectiveFilter, setObjectiveFilter] = useState<'all' | StrategyObjective>('all')
  const [searchText, setSearchText] = useState('')
  const [sortKey, setSortKey] = useState<MatrixSortKey>('priority')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc')
  const [overlayIds, setOverlayIds] = useState<number[]>([])

  const familyMap = useMemo(() => new Map(families.map((f) => [f.hypothesis_family, f])), [families])

  const enrichedRows = useMemo<EnrichedRow[]>(() => {
    return groups.map((group) => {
      const rec = group.promotedVersion ?? group.latest
      const trialReport = parseStrategyReport(rec.latest_trial?.report)
      const fallbackReport = parseStrategyReport(rec.latest_report)
      const report = trialReport ?? fallbackReport
      const fdr = rec.hypothesis_family ? (familyMap.get(rec.hypothesis_family) ?? null) : null
      const cagrBPct = report?.reality_gap_dev?.compounded.cagr_b != null ? report.reality_gap_dev.compounded.cagr_b * 100 : null
      const benchB = report?.dev_benchmark?.cagr_b_stage_b_pct ?? null
      const rawMdd = report?.mdd_strat_dev_stage_b_frac ?? fallbackReport?.mdd_strat_dev_stage_b_frac ?? null
      const latestVerdict = rec.latest_trial?.verdict ?? report?.verdict ?? null
      const reportProtocol = rec.latest_trial?.protocol_version ?? report?.protocol_version ?? null
      const isLegacyProtocol = Boolean(
        (report && rec.latest_trial == null && rec.status !== 'draft') ||
          (protocolVersion != null && reportProtocol != null && reportProtocol !== protocolVersion),
      )

      return {
        group,
        rec,
        report,
        symbols: readStrategySymbols(rec),
        cagrBPct,
        activeCagrPp: cagrBPct != null && benchB != null ? cagrBPct - benchB : null,
        sharpeB: report?.dev_hac_stage_b?.sr_ann ?? null,
        mddBPct: rawMdd != null ? rawMdd * 100 : null,
        latestVerdict,
        reportProtocol,
        isLegacyProtocol,
        legacyVersionTag: shortProtocolVersion(reportProtocol),
        gateProgress: computeStrategyGateProgress(rec, report, fdr),
      }
    })
  }, [familyMap, groups, protocolVersion])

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
    const valOf = (r: EnrichedRow): number | null =>
      sortKey === 'cagr_b' ? r.cagrBPct : sortKey === 'sharpe_b' ? r.sharpeB : sortKey === 'mdd_b' ? (r.mddBPct != null ? -Math.abs(r.mddBPct) : null) : r.gateProgress.passedCount
    return [...list].sort((a, b) => {
      const va = valOf(a)
      const vb = valOf(b)
      if (va == null && vb == null) return a.group.key.localeCompare(b.group.key)
      if (va == null) return 1
      if (vb == null) return -1
      return va === vb ? a.group.key.localeCompare(b.group.key) : (va - vb) * dir
    })
  }, [enrichedRows, objectiveFilter, searchText, sortDir, sortKey, statusFilter])

  const toggleSort = (key: MatrixSortKey) => {
    if (sortKey === key) setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
    else { setSortKey(key); setSortDir('desc') }
  }
  const toggleOverlayId = (id: number) => {
    setOverlayIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : prev.length >= MAX_OVERLAY ? prev : [...prev, id]))
  }

  const activeRowMap = useMemo(() => new Map(enrichedRows.map((r) => [r.rec.id, r])), [enrichedRows])
  const validOverlayIds = useMemo(() => overlayIds.filter((id) => activeRowMap.has(id)), [activeRowMap, overlayIds])
  const selectedRow = enrichedRows.find((r) => r.group.key === selectedGroupKey) ?? null

  return (
    <div className="flex flex-col gap-3">
      <section aria-label="策略排行榜矩阵" className="overflow-hidden rounded-lg border border-border bg-surface">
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
                <StatusBadge tone="info">{selectedRow.gateProgress.passedCount}/{selectedRow.gateProgress.totalCount} 门控</StatusBadge>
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
                <span>叠加对比 {validOverlayIds.length}/{MAX_OVERLAY}</span>
                <button type="button" onClick={() => setOverlayIds([])} aria-label="清除叠加选择" className="ml-1 hover:text-primary">
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </StatusBadge>
            )}
            {!collapsed && (
              <div className="relative">
                <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted" aria-hidden="true" />
                <input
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

        {!collapsed && (
          filteredAndSorted.length === 0 ? (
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
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap"><SortHeader label="CAGR(B) / Active" active={sortKey === 'cagr_b'} direction={sortDir} onClick={() => toggleSort('cagr_b')} /></th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap"><SortHeader label="HAC Sharpe" active={sortKey === 'sharpe_b'} direction={sortDir} onClick={() => toggleSort('sharpe_b')} /></th>
                    <th className="h-9 px-2.5 text-right font-medium whitespace-nowrap"><SortHeader label="MaxDD (B)" active={sortKey === 'mdd_b'} direction={sortDir} onClick={() => toggleSort('mdd_b')} /></th>
                    <th className="h-9 px-2.5 text-left font-medium whitespace-nowrap"><SortHeader label="门控进度" active={sortKey === 'gates'} direction={sortDir} onClick={() => toggleSort('gates')} align="left" /></th>
                    <th className="h-9 px-3 text-right font-medium whitespace-nowrap">裁决</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredAndSorted.map((row) => {
                    const isSelected = selectedGroupKey === row.group.key
                    const isChecked = validOverlayIds.includes(row.rec.id)
                    const stMeta = STRATEGY_STATUS_META[row.rec.status]
                    const objMeta = STRATEGY_OBJECTIVE_META[row.rec.objective_enum]
                    return (
                      <tr
                        key={row.group.key}
                        aria-selected={isSelected}
                        onClick={() => onSelectStrategy(row.group.key)}
                        className={cn('h-10 cursor-pointer border-b border-border last:border-b-0 transition-colors', isSelected ? 'bg-hover' : 'hover:bg-hover/60')}
                      >
                        <td className="px-2.5 py-2 text-center" onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            checked={isChecked}
                            disabled={!isChecked && validOverlayIds.length >= MAX_OVERLAY}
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
                              onClick={(e) => { e.stopPropagation(); onSelectStrategy(row.group.key) }}
                              className="truncate text-left font-semibold text-primary hover:text-info"
                            >
                              {row.group.name}
                            </button>
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 pl-4 text-xs text-muted">
                            <span className="font-mono">{row.group.key} v{row.rec.version}</span>
                            {row.symbols.slice(0, 3).map((sym) => (
                              <button
                                key={sym}
                                type="button"
                                onClick={(e) => { e.stopPropagation(); openQuickFact(sym) }}
                                className="rounded border border-border bg-canvas px-1.5 py-0 font-mono text-xs text-secondary hover:border-info hover:text-info"
                              >
                                {sym}
                              </button>
                            ))}
                            {row.symbols.length > 3 && <span className="font-mono">+{row.symbols.length - 3}</span>}
                          </div>
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap"><StatusBadge tone={objMeta.tone}>{objMeta.shortLabel}</StatusBadge></td>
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
                        <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap text-primary">{fmtFixed(row.sharpeB, 2, true)}</td>
                        <td className="px-2.5 py-2 text-right font-mono whitespace-nowrap">
                          {row.mddBPct != null ? <span className="text-neg">-{row.mddBPct.toFixed(1)}%</span> : <span className="text-muted">—</span>}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <div className="flex items-center gap-0.5" aria-label={`门控进度 ${row.gateProgress.passedCount}/${row.gateProgress.totalCount}`}>
                              {row.gateProgress.gates.map((g) => (
                                <span key={g.id} title={`${g.label}: ${g.observedLabel}`} className={cn('inline-block h-2.5 w-1.5 rounded-[1px]', g.status === 'pass' ? 'bg-emerald-400' : g.status === 'fail' ? 'bg-rose-400/80' : 'bg-elevated')} />
                              ))}
                            </div>
                            <span className="font-mono text-xs text-secondary">{row.gateProgress.passedCount}/{row.gateProgress.totalCount}</span>
                          </div>
                        </td>
                        <td className="px-3 py-2 text-right whitespace-nowrap">
                          {row.rec.promotable_trial_id != null ? (
                            <StatusBadge tone="pos">PROMO</StatusBadge>
                          ) : row.latestVerdict ? (
                            <div className="inline-flex items-center justify-end gap-1.5">
                              <StatusBadge tone={STRATEGY_VERDICT_META[row.latestVerdict]?.tone ?? 'neutral'}>
                                {row.latestVerdict.toUpperCase()}
                              </StatusBadge>
                              {row.isLegacyProtocol && (
                                <StatusBadge
                                  tone="warn"
                                  title={`该裁决来自旧协议 ${row.reportProtocol ?? '历史版本'}，需在当前协议${protocolVersion ? `（${protocolVersion}）` : ''}下重新探索入账`}
                                >
                                  {row.legacyVersionTag ? `${row.legacyVersionTag} 待重验` : '待重验'}
                                </StatusBadge>
                              )}
                            </div>
                          ) : (
                            <span className="text-xs text-muted">未试验</span>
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

      {validOverlayIds.length >= 2 && (
        <MultiStrategyOverlayCard ids={validOverlayIds} rowMap={activeRowMap} onClear={() => setOverlayIds([])} />
      )}
    </div>
  )
}

function MultiStrategyOverlayCard({ ids, rowMap, onClear }: { ids: number[]; rowMap: Map<number, EnrichedRow>; onClear: () => void }) {
  const [chartMode, setChartMode] = useState<'equity' | 'drawdown'>('equity')
  const [scaleMode, setScaleMode] = useState<'normal' | 'log'>('normal')
  const [corrBasis, setCorrBasis] = useState<'total' | 'active'>('total')

  const compareQuery = useQuery({ ...strategiesCompareQuery(ids, 'dev_only'), enabled: ids.length >= 2 })
  const fallbackQueries = useQueries({
    queries: ids.map((id) => ({ ...strategyTearsheetQuery(id, 'dev_only', 'daily'), enabled: !compareQuery.isPending && !compareQuery.data })),
  })

  const { chartSeries, compareItems, commonRangeLabel, corrMatrix } = useMemo(() => {
    const cmp = compareQuery.data
    if (cmp && cmp.dates.length > 1 && cmp.items.length >= 2) {
      const built: ChartSeriesConfig[] = cmp.items.map((item, idx) => {
        const vals = chartMode === 'equity' ? item.normalized_equity_b : item.underwater_dd_b
        const rawPts = cmp.dates.map((d, i) => ({ time: d, value: vals[i] })).filter((p): p is { time: string; value: number } => isFiniteNum(p.value))
        const maxAbs = chartMode === 'drawdown' ? rawPts.reduce((a, p) => Math.max(a, Math.abs(p.value)), 0) : 0
        const pts = chartMode === 'drawdown' && maxAbs > 0 && maxAbs <= 1.0001 ? rawPts.map((p) => ({ time: p.time, value: p.value * 100 })) : rawPts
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
        chartSeries: built,
        compareItems: cmp.items,
        commonRangeLabel: cmp.common_start && cmp.common_end ? `${cmp.common_start} ~ ${cmp.common_end}（${cmp.n_common_sessions} 日重叠）` : `${cmp.dates.length} 日`,
        corrMatrix: cmp.correlation_matrix,
      }
    }
    const loaded = fallbackQueries.map((q) => q.data).filter((d): d is NonNullable<typeof d> => d != null && d.series.dates.length > 1)
    if (loaded.length < 2) {
      return {
        chartSeries: [] as ChartSeriesConfig[],
        compareItems: ids.map((id) => rowMap.get(id)).filter((r): r is EnrichedRow => r != null).map((r) => ({
          strategy_id: r.rec.id, strategy_key: r.group.key, version: r.rec.version,
          cagr_b_pct: r.cagrBPct, active_cagr_pp: r.activeCagrPp, hac_sharpe_b: r.sharpeB, mdd_b_pct: r.mddBPct,
        })),
        commonRangeLabel: null,
        corrMatrix: null,
      }
    }
    let common = new Set(loaded[0]!.series.dates)
    for (let i = 1; i < loaded.length; i += 1) {
      const s = new Set(loaded[i]!.series.dates)
      common = new Set([...common].filter((d) => s.has(d)))
    }
    const commonDates = [...common].sort()
    const built: ChartSeriesConfig[] = loaded.map((ts, idx) => {
      const idxMap = new Map(ts.series.dates.map((d, i) => [d, i]))
      const firstEq = commonDates.map((d) => ts.series.equity_b[idxMap.get(d)!]).find((v): v is number => isFiniteNum(v) && v > 0) ?? 1
      const data = commonDates.map((d) => {
        const i = idxMap.get(d)!
        const raw = chartMode === 'equity' ? ts.series.equity_b[i] : ts.series.underwater_dd_b[i]
        if (!isFiniteNum(raw)) return { time: d }
        return { time: d, value: chartMode === 'equity' ? raw / firstEq : Math.abs(raw) <= 1.0001 ? raw * 100 : raw }
      })
      return { id: `fb-${ts.strategy_id}`, label: `${ts.strategy_key} v${ts.version}`, kind: 'line', color: CATEGORICAL_8[idx % CATEGORICAL_8.length], lineWidth: 2, data }
    })
    return {
      chartSeries: built,
      compareItems: loaded.map((ts) => {
        const r = rowMap.get(ts.strategy_id)
        return { strategy_id: ts.strategy_id, strategy_key: ts.strategy_key, version: ts.version, cagr_b_pct: r?.cagrBPct ?? null, active_cagr_pp: r?.activeCagrPp ?? null, hac_sharpe_b: r?.sharpeB ?? null, mdd_b_pct: r?.mddBPct ?? null }
      }),
      commonRangeLabel: commonDates.length >= 2 ? `${commonDates[0]} ~ ${commonDates[commonDates.length - 1]}（${commonDates.length} 日重叠）` : null,
      corrMatrix: null,
    }
  }, [chartMode, compareQuery.data, fallbackQueries, ids, rowMap])

  const activeMatrix = corrMatrix ? (corrBasis === 'active' ? corrMatrix.active_return_corr : corrMatrix.total_return_corr) : null

  return (
    <section aria-label="多策略叠加对比卡" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-body font-semibold text-primary">多策略叠加对比 ({ids.length} 组 · Stage B)</h3>
          {commonRangeLabel && <span className="font-mono text-xs text-muted">{commonRangeLabel}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Segmented ariaLabel="叠加对比模式" value={chartMode} options={OVERLAY_OPTIONS} onChange={setChartMode} size="xs" />
          {chartMode === 'equity' && <Segmented ariaLabel="叠加对比坐标轴尺度" value={scaleMode} options={SCALE_OPTIONS} onChange={setScaleMode} size="xs" />}
          <button type="button" onClick={onClear} className="rounded-md border border-border-strong bg-canvas px-2.5 py-1 text-xs text-secondary hover:bg-hover hover:text-primary">关闭对比</button>
        </div>
      </div>

      {chartSeries.length >= 2 && (
        <LightweightChartWrapper
          series={chartSeries}
          height={260}
          priceScaleMode={chartMode === 'equity' ? scaleMode : 'normal'}
          priceLines={[chartMode === 'equity' ? { price: 1, color: CHART_COLORS.gridStrong, title: '1.00×' } : { price: 0, color: CHART_COLORS.gridStrong, title: '0%' }]}
          testId="multi-strategy-overlay-chart"
        />
      )}

      <div className="grid gap-3 xl:grid-cols-2">
        <div className="overflow-x-auto rounded-md border border-border bg-canvas">
          <table className="w-full border-collapse text-table tabular-nums" aria-label="多策略核心指标并排表">
            <thead className="border-b border-border bg-surface text-xs text-secondary">
              <tr>
                <th className="h-9 px-3 text-left font-medium">策略</th>
                <th className="h-9 px-2.5 text-right font-medium">CAGR (B)</th>
                <th className="h-9 px-2.5 text-right font-medium">Active</th>
                <th className="h-9 px-2.5 text-right font-medium">HAC Sharpe</th>
                <th className="h-9 px-3 text-right font-medium">MaxDD (B)</th>
              </tr>
            </thead>
            <tbody>
              {compareItems.map((it, idx) => (
                <tr key={it.strategy_id} className="h-10 border-b border-border last:border-b-0">
                  <td className="px-3 py-2 font-mono text-primary whitespace-nowrap">
                    <span className="mr-2 inline-block h-2.5 w-2.5 rounded-full" style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }} />
                    {it.strategy_key} v{it.version}
                  </td>
                  <td className={cn('px-2.5 py-2 text-right font-mono', it.cagr_b_pct == null ? 'text-muted' : it.cagr_b_pct > 0 ? 'text-pos' : it.cagr_b_pct < 0 ? 'text-neg' : 'text-primary')}>{fmtPctVal(it.cagr_b_pct, 2, true)}</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtPpVal(it.active_cagr_pp, 2, true)}</td>
                  <td className="px-2.5 py-2 text-right font-mono">{fmtFixed(it.hac_sharpe_b, 2, true)}</td>
                  <td className="px-3 py-2 text-right font-mono text-neg">{it.mdd_b_pct != null ? `-${Math.abs(it.mdd_b_pct).toFixed(1)}%` : '—'}</td>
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
                  {corrMatrix.labels.map((lb) => <th key={lb} className="px-2 py-1 text-right font-normal truncate max-w-[100px]">{lb}</th>)}
                </tr>
              </thead>
              <tbody>
                {corrMatrix.labels.map((lb, rIdx) => (
                  <tr key={lb}>
                    <td className="px-2 py-1 text-secondary truncate max-w-[100px]">{lb}</td>
                    {corrMatrix.labels.map((_, cIdx) => {
                      const rho = activeMatrix[rIdx]?.[cIdx] ?? null
                      return (
                        <td key={`${rIdx}-${cIdx}`} style={darkCorrCellStyle(rho, rIdx === cIdx)} className="rounded px-2 py-1.5 text-right">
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
