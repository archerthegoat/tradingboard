import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Grid3X3 } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  type KnownVolRegimeLabel,
  type NormalizedHeatmapCell,
  type RegimePerformanceMetrics,
  regimeMatrixQuery,
} from '@/api/queries'
import {
  getCrossAssetBreadthCounts,
  getCrossAssetHeatmapCells,
  getRegimeMap,
} from '@/api/v4QuantTypes'
import {
  DARK_HATCHED_NA_STYLE,
  darkDivergingCellStyle,
  darkEs95CellStyle,
  darkSessionCountCellStyle,
} from '@/components/charts/chartTheme'
import { MethodNote, Segmented } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  CANONICAL_ASSET_CLASSES,
  fmtEs95Loss,
  fmtFiniteFixed,
  fmtFinitePct,
  fmtFinitePp,
  formatAssetClassLabel,
  isFiniteNum,
  SPLIT_MODE_META,
  VOL_REGIME_META,
  VOL_REGIME_ORDER,
} from './v4QuantFormat'

export type HeatmapMetricKey = 'ann_active_pp' | 'hac_sharpe' | 'hist_es_95_pct' | 'n_sessions'

const METRIC_OPTIONS: ReadonlyArray<{ value: HeatmapMetricKey; label: string }> = [
  { value: 'ann_active_pp', label: '年化超额' },
  { value: 'hac_sharpe', label: 'HAC 夏普' },
  { value: 'hist_es_95_pct', label: 'ES95 尾险' },
  { value: 'n_sessions', label: '样本数' },
]

function metricColorStyle(metric: HeatmapMetricKey, value: number | null): {
  backgroundColor?: string
  color?: string
} {
  if (!isFiniteNum(value)) return {}
  if (metric === 'ann_active_pp') return darkDivergingCellStyle(value, 10)
  if (metric === 'hac_sharpe') return darkDivergingCellStyle(value, 1.5)
  if (metric === 'hist_es_95_pct') return darkEs95CellStyle(value, 6)
  return darkSessionCountCellStyle(value, 1000)
}

function readRegimeMetricValue(
  row: RegimePerformanceMetrics | undefined,
  metric: HeatmapMetricKey,
): number | null {
  if (!row) return null
  if (metric === 'n_sessions') return isFiniteNum(row.n_sessions) ? row.n_sessions : null
  if (row.low_sample) return null
  const val = row[metric]
  return isFiniteNum(val) ? val : null
}

function readHeatmapCellMetricValue(
  cell: NormalizedHeatmapCell | undefined,
  metric: HeatmapMetricKey,
): number | null {
  if (!cell) return null
  if (metric === 'n_sessions') return isFiniteNum(cell.n_sessions) ? cell.n_sessions : null
  if (cell.low_sample) return null
  const val = cell[metric]
  return isFiniteNum(val) ? val : null
}

function formatMetricValue(metric: HeatmapMetricKey, value: number | null): string {
  if (!isFiniteNum(value)) return 'N/A'
  if (metric === 'ann_active_pp') return fmtFinitePp(value, 2, true)
  if (metric === 'hac_sharpe') return fmtFiniteFixed(value, 2, true)
  if (metric === 'hist_es_95_pct') return fmtEs95Loss(value, 2)
  return `${Math.round(value).toLocaleString('en-US')}日`
}

export function VolRegimeHeatmapCard({
  strategyId,
  eventId,
  cliHint,
}: {
  strategyId?: number | null
  eventId?: number | null
  cliHint?: string
}) {
  const [metric, setMetric] = useState<HeatmapMetricKey>('ann_active_pp')
  const [hoveredCell, setHoveredCell] = useState<NormalizedHeatmapCell | null>(null)
  const [expandedCrossAssetKey, setExpandedCrossAssetKey] = useState<string | null>(null)

  const enabled = (strategyId != null && strategyId > 0) || (eventId != null && eventId > 0)
  const targetKey = strategyId != null && strategyId > 0 ? `strategy:${strategyId}` : eventId != null && eventId > 0 ? `event:${eventId}` : ''
  const crossAssetRequested = Boolean(targetKey) && expandedCrossAssetKey === targetKey

  const query = useQuery({
    ...regimeMatrixQuery({ strategyId, eventId, includeCrossAsset: false }),
    enabled,
  })

  const data = query.data
  const crossAssetQuery = useQuery({
    ...regimeMatrixQuery({ strategyId, eventId, includeCrossAsset: true }),
    enabled: enabled && crossAssetRequested && data?.cross_asset == null,
  })

  const stability = data?.stability ?? null
  const crossAsset = data?.cross_asset ?? (crossAssetRequested ? crossAssetQuery.data?.cross_asset ?? null : null)
  const regimeMap = useMemo(() => getRegimeMap(stability), [stability])
  const heatmapCells = useMemo(() => getCrossAssetHeatmapCells(crossAsset), [crossAsset])

  const cellIndex = useMemo(() => {
    const map = new Map<string, NormalizedHeatmapCell>()
    for (const cell of heatmapCells) {
      map.set(`${cell.asset_class}::${cell.regime}`, cell)
    }
    return map
  }, [heatmapCells])

  const { heatmapAssetClasses, omittedAssetClassCount } = useMemo(() => {
    const summaries = crossAsset?.asset_class_summaries
    const present = new Set(heatmapCells.map((c) => c.asset_class))
    const ordered: string[] = []
    for (const ac of CANONICAL_ASSET_CLASSES) {
      if (present.has(ac)) ordered.push(ac)
    }
    for (const ac of present) {
      if (!ordered.includes(ac)) ordered.push(ac)
    }
    const visible: string[] = []
    for (const ac of ordered) {
      const summary = summaries?.[ac]
      if (summary && typeof summary.n_valid_assets === 'number' && summary.n_valid_assets === 0) {
        continue
      }
      const hasEvaluatedRegime = VOL_REGIME_ORDER.some((regKey) => {
        const cell = cellIndex.get(`${ac}::${regKey}`)
        if (!cell || cell.low_sample) return false
        return (
          isFiniteNum(cell.ann_active_pp) ||
          isFiniteNum(cell.hac_sharpe) ||
          isFiniteNum(cell.hist_es_95_pct)
        )
      })
      if (hasEvaluatedRegime) {
        visible.push(ac)
      }
    }
    return {
      heatmapAssetClasses: visible,
      omittedAssetClassCount: ordered.length - visible.length,
    }
  }, [cellIndex, crossAsset?.asset_class_summaries, heatmapCells])

  const defaultCliHint =
    cliHint ??
    (strategyId != null && strategyId > 0
      ? `tb math regime-matrix --strategy ${strategyId}`
      : eventId != null && eventId > 0
        ? `tb math regime-matrix --event ${eventId}`
        : 'tb math regime-matrix --strategy <id>')

  if (!enabled) return null

  if (query.isPending) {
    return (
      <div
        role="status"
        aria-busy="true"
        aria-label="波动率分期稳定性热力图加载中"
        className="rounded-lg border border-border bg-surface p-3.5 text-xs text-muted-foreground"
      >
        <div className="flex items-center justify-between">
          <span className="font-semibold text-foreground">因果波动率分期稳定性与跨资产热力矩阵</span>
          <span className="text-[11px]">加载中…</span>
        </div>
        <div className="mt-2.5 grid grid-cols-2 gap-2 lg:grid-cols-4">
          <div className="h-20 animate-pulse rounded border border-border bg-inset" />
          <div className="h-20 animate-pulse rounded border border-border bg-inset" />
          <div className="h-20 animate-pulse rounded border border-border bg-inset" />
          <div className="h-20 animate-pulse rounded border border-border bg-inset" />
        </div>
      </div>
    )
  }

  if (query.isError || !data || (!stability && !crossAsset)) {
    return (
      <section
        aria-label="波动率分期稳定性热力图"
        className="flex flex-col gap-1.5 rounded-lg border border-dashed border-border bg-surface p-3.5 text-xs"
      >
        <div className="flex items-center gap-1.5 font-semibold text-foreground">
          <Grid3X3 className="h-3.5 w-3.5 text-info" aria-hidden="true" />
          <span>因果波动率分期稳定性与跨资产热力矩阵</span>
        </div>
        <p className="text-muted-foreground">
          暂无波动率分期稳定性数据（v4 数学接口未就绪或当前对象尚未生成可分层评估序列）。
        </p>
        <p className="font-mono text-[11px] text-muted-foreground">
          只读审计 · 运行 CLI: {defaultCliHint}
        </p>
      </section>
    )
  }

  const splitMeta = SPLIT_MODE_META[data.split] ?? SPLIT_MODE_META.dev_only
  const worstRegimeMeta =
    stability?.worst_regime_key && stability.worst_regime_key in VOL_REGIME_META
      ? VOL_REGIME_META[stability.worst_regime_key as KnownVolRegimeLabel]
      : null
  const breadthCounts = getCrossAssetBreadthCounts(crossAsset)

  return (
    <section
      aria-label="波动率分期稳定性热力图"
      className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-3.5 text-xs"
    >
      {/* Header & Split / Warning Badges + Read-Only Metric Toggle */}
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
            <Grid3X3 className="h-4 w-4 text-info" aria-hidden="true" />
            <span>因果波动率分期稳定性（4 态 Regime）</span>
          </h3>
          <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', splitMeta.chip)}>
            {splitMeta.label}
          </span>
          {data.basis && (
            <span className="rounded border border-border bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
              口径 {data.basis}
            </span>
          )}
          {stability?.regime_concentration_flag && (
            <span className="inline-flex items-center gap-1 rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
              <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>单一波动期依赖警示</span>
            </span>
          )}
          {crossAsset?.overfit_to_single_asset_flag && (
            <span className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
              <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>单品种过拟合警示</span>
            </span>
          )}
          <MethodNote label="口径" title="严格因果波动率分层与低样本灰置口径">
            <div className="space-y-1.5">
              <p>
                所有交易日 t 的波动率分期严格由 <code className="font-mono">≤ t - 1</code>{' '}
                的历史滚动分位判定（低波 &lt;P25、常态 P25–P75、高波 P75–P90、危机 ≥P90），杜绝未来信息泄漏。
              </p>
              <p>
                未晋升规格强制在 Dev 截断样本内评估；低样本单元（<code className="font-mono">low_sample=true</code>
                ）统一暗纹斜线标注 <code className="font-mono">N/A</code>，不作夸大外推。
              </p>
              <p>
                若超额收益高度集中在单一波动分期则点亮「单一波动期依赖警示」；若跨资产有效独立资产数偏低或仅在单一品种成立则点亮「单品种过拟合警示」。
              </p>
            </div>
          </MethodNote>
        </div>

        <Segmented
          ariaLabel="热力图指标切换"
          value={metric}
          options={METRIC_OPTIONS}
          onChange={setMetric}
          size="xs"
        />
      </div>

      {/* Part A: 4-State Causal Volatility Regime Breakdown */}
      {stability && (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] text-muted-foreground tabular-nums">
            <span>
              覆盖分期 <strong className="font-mono text-foreground">{stability.covered_regimes}/4</strong>
            </span>
            <span>
              正超额分期 <strong className="font-mono text-foreground">{stability.positive_regimes_count}/4</strong>
            </span>
            <span>
              分期离散度{' '}
              <strong className="font-mono text-foreground">
                {fmtFinitePp(stability.regime_active_dispersion, 2, false)}
              </strong>
            </span>
            <span>
              最弱分期{' '}
              <strong className="font-mono text-foreground">
                {worstRegimeMeta ? worstRegimeMeta.shortLabel : stability.worst_regime_key ?? '—'}{' '}
                ({fmtFinitePp(stability.worst_regime_active_pp, 2, true)})
              </strong>
            </span>
            <span>
              危机尾部超额{' '}
              <strong className="font-mono text-foreground">
                {fmtFinitePp(stability.crisis_tail_alpha_pp, 2, true)}
              </strong>
            </span>
          </div>

          <div
            role="region"
            aria-label="四态波动率分期明细"
            className="grid grid-cols-2 gap-2 lg:grid-cols-4 tabular-nums"
          >
            {VOL_REGIME_ORDER.map((regKey) => {
              const regMeta = VOL_REGIME_META[regKey]
              const row = regimeMap[regKey]
              const val = readRegimeMetricValue(row, metric)
              const isNaCell = metric !== 'n_sessions' && (!row || row.low_sample || !isFiniteNum(val))
              const colorStyle = isNaCell ? DARK_HATCHED_NA_STYLE : metricColorStyle(metric, val)

              return (
                <article
                  key={regKey}
                  aria-label={`分期 ${regMeta.label}`}
                  data-regime={regKey}
                  data-low-sample={row?.low_sample ? 'true' : 'false'}
                  style={colorStyle}
                  className={cn(
                    'flex flex-col justify-between gap-1.5 rounded-lg border p-2.5',
                    isNaCell
                      ? 'border-dashed border-border-strong text-muted-foreground'
                      : 'border-white/10',
                  )}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="inline-flex items-center gap-1 text-[11px] font-semibold">
                      <span aria-hidden="true" className={cn('h-2 w-2 rounded-full', regMeta.dot)} />
                      <span>{regMeta.label}</span>
                    </span>
                    {row?.low_sample && (
                      <span className="rounded border border-border bg-canvas/85 px-1 py-0 text-[9px] font-medium text-slate-300">
                        低样本
                      </span>
                    )}
                  </div>

                  <div className="font-mono text-base font-semibold tracking-tight">
                    {isNaCell ? 'N/A' : formatMetricValue(metric, val)}
                  </div>

                  <dl className="grid grid-cols-2 gap-x-2 gap-y-0.5 rounded border border-white/10 bg-canvas/75 px-2 py-1 text-[10px] text-slate-200">
                    <div>
                      <dt className="text-slate-400">样本占比</dt>
                      <dd className="font-mono font-medium">
                        {row ? `${row.n_sessions}日 (${fmtFinitePct(row.pct_of_sample, 0)})` : '—'}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">CAGR 贡献</dt>
                      <dd className="font-mono font-medium">
                        {row?.low_sample ? 'N/A' : fmtFinitePp(row?.cagr_contrib_pp, 2, true)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">年化收益</dt>
                      <dd className="font-mono font-medium">
                        {row?.low_sample ? 'N/A' : fmtFinitePct(row?.ann_return_pct, 1, true)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-400">ES95 / 夏普</dt>
                      <dd className="font-mono font-medium">
                        {row?.low_sample
                          ? 'N/A'
                          : `${fmtEs95Loss(row?.hist_es_95_pct, 1)} / ${fmtFiniteFixed(row?.hac_sharpe, 2, true)}`}
                      </dd>
                    </div>
                  </dl>
                </article>
              )
            })}
          </div>
        </div>
      )}

      {/* Part B: Optional 7-Asset-Class × 4-Regime 2D Heatmap Grid (opt-in on demand) */}
      {crossAsset ? (
        <div
          role="region"
          aria-label="跨资产与波动分期二维热力矩阵"
          className="flex flex-col gap-2 border-t border-border pt-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] tabular-nums">
              <span className="font-semibold text-foreground">跨资产大类 × 波动分期二维热力矩阵</span>
              <span className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-foreground">
                有效独立资产数 N_eff ={' '}
                <strong className="font-mono">{fmtFiniteFixed(crossAsset.effective_independent_assets, 2)}</strong>
              </span>
              <span className="text-muted-foreground">
                正超额资产{' '}
                <strong className="font-mono text-foreground">
                  {breadthCounts.positiveAssets ?? '—'}/{breadthCounts.totalAssets ?? '—'}
                </strong>
              </span>
              <span className="text-muted-foreground">
                正超额大类{' '}
                <strong className="font-mono text-foreground">
                  {breadthCounts.positiveClasses ?? '—'}/{breadthCounts.totalClasses ?? '—'}
                </strong>
              </span>
              <span className="text-muted-foreground">
                跨资产中位超额{' '}
                <strong className="font-mono text-foreground">
                  {fmtFinitePp(crossAsset.cross_asset_median_active_pp, 2, true)}
                </strong>
              </span>
              {omittedAssetClassCount > 0 && (
                <span className="text-[10px] text-muted-foreground">
                  · 已隐藏 {omittedAssetClassCount} 个无有效样本大类
                </span>
              )}
            </div>
            {crossAsset.overfit_to_single_asset_flag && (
              <span className="inline-flex items-center gap-1 rounded border border-rose-500/35 bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-medium text-rose-300">
                <AlertTriangle className="h-3 w-3" aria-hidden="true" />
                <span>跨资产泛化不足 · 警惕单品种过拟合</span>
              </span>
            )}
          </div>

          {heatmapAssetClasses.length > 0 ? (
            <>
              <div className="overflow-x-auto">
                <table className="w-full border-separate border-spacing-1 text-xs tabular-nums">
                  <thead>
                    <tr className="text-[11px] text-muted-foreground">
                      <th className="w-32 px-2 py-1 text-left font-normal">资产大类</th>
                      {VOL_REGIME_ORDER.map((regKey) => (
                        <th key={regKey} className="px-2 py-1 text-center font-medium">
                          {VOL_REGIME_META[regKey].label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {heatmapAssetClasses.map((ac) => (
                      <tr key={ac}>
                        <th scope="row" className="px-2 py-1 text-left text-[11px] font-medium text-foreground">
                          {formatAssetClassLabel(ac)}
                        </th>
                        {VOL_REGIME_ORDER.map((regKey) => {
                          const cell = cellIndex.get(`${ac}::${regKey}`)
                          const val = readHeatmapCellMetricValue(cell, metric)
                          const isNaCell =
                            metric !== 'n_sessions' && (!cell || cell.low_sample || !isFiniteNum(val))
                          const cellStyle = isNaCell ? DARK_HATCHED_NA_STYLE : metricColorStyle(metric, val)
                          const display = isNaCell
                            ? 'N/A'
                            : formatMetricValue(metric, val)
                          const isHovered =
                            hoveredCell?.asset_class === ac && hoveredCell?.regime === regKey
                          return (
                            <td key={`${ac}-${regKey}`} className="p-0">
                              <button
                                type="button"
                                data-cell={`${ac}:${regKey}`}
                                data-na={isNaCell ? 'true' : 'false'}
                                onMouseEnter={() => setHoveredCell(cell ?? null)}
                                onFocus={() => setHoveredCell(cell ?? null)}
                                onClick={() => setHoveredCell(cell ?? null)}
                                style={cellStyle}
                                title={
                                  cell
                                    ? `${formatAssetClassLabel(ac)} × ${VOL_REGIME_META[regKey].shortLabel}${cell.low_sample ? '（低样本）' : ''}：样本 ${cell.n_sessions}日 · 超额 ${cell.low_sample ? 'N/A' : fmtFinitePp(cell.ann_active_pp, 2, true)} · 夏普 ${cell.low_sample ? 'N/A' : fmtFiniteFixed(cell.hac_sharpe, 2, true)} · ES95 ${cell.low_sample ? 'N/A' : fmtEs95Loss(cell.hist_es_95_pct, 2)}`
                                    : `${formatAssetClassLabel(ac)} × ${VOL_REGIME_META[regKey].shortLabel}：N/A`
                                }
                                className={cn(
                                  'flex h-9 w-full flex-col items-center justify-center rounded border font-mono text-[11px] font-medium transition-shadow',
                                  isNaCell
                                    ? 'border-dashed border-border-strong text-muted-foreground'
                                    : 'border-white/10',
                                  isHovered && 'ring-1 ring-sky-400',
                                )}
                              >
                                <span>{display}</span>
                                {cell?.low_sample && metric === 'n_sessions' && (
                                  <span className="font-sans text-[9px] font-normal text-slate-400">低样本</span>
                                )}
                              </button>
                            </td>
                          )
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {hoveredCell && (
                <div
                  role="status"
                  aria-live="polite"
                  className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-inset px-2.5 py-1.5 text-[11px] text-muted-foreground tabular-nums"
                >
                  <span className="font-medium text-foreground">
                    {formatAssetClassLabel(hoveredCell.asset_class)} ×{' '}
                    {VOL_REGIME_META[hoveredCell.regime]?.label ?? hoveredCell.regime}
                    {hoveredCell.low_sample && '（低样本）'}
                  </span>
                  <span className="font-mono">
                    样本 {hoveredCell.n_sessions}日 · 年化超额{' '}
                    {hoveredCell.low_sample ? 'N/A' : fmtFinitePp(hoveredCell.ann_active_pp, 2, true)} · HAC 夏普{' '}
                    {hoveredCell.low_sample ? 'N/A' : fmtFiniteFixed(hoveredCell.hac_sharpe, 2, true)} · ES95{' '}
                    {hoveredCell.low_sample ? 'N/A' : fmtEs95Loss(hoveredCell.hist_es_95_pct, 2)}
                  </span>
                </div>
              )}
            </>
          ) : (
            <p className="rounded border border-dashed border-border bg-inset/60 px-3 py-3 text-center text-[11px] text-muted-foreground">
              暂无跨资产大类热力单元数据。
            </p>
          )}
        </div>
      ) : strategyId != null && strategyId > 0 ? (
        <div
          role="region"
          aria-label="跨资产稳健性按需扫描"
          className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5 text-[11px]"
        >
          <div className="flex flex-col gap-0.5">
            <span className="font-semibold text-foreground">跨资产大类 × 波动分期二维热力矩阵</span>
            <span className="text-muted-foreground">
              {crossAssetQuery.isFetching
                ? '正在按需计算多资产克隆回测与有效独立资产数 N_eff…'
                : crossAssetQuery.isError
                  ? '跨资产矩阵读取失败，可稍后重试或运行 CLI 审计。'
                  : crossAssetRequested && crossAssetQuery.isSuccess
                    ? '当前策略暂无可计算的跨资产泛化单元（仅单标的策略支持跨资产克隆扫描）。'
                    : '默认折叠以避免切换策略时触发多资产回测；点击右侧按钮按需加载。'}
            </span>
          </div>
          {!crossAssetRequested && (
            <button
              type="button"
              onClick={() => setExpandedCrossAssetKey(targetKey)}
              className="rounded border border-sky-400/40 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-200 transition-colors hover:bg-sky-500/20"
            >
              展开跨资产稳健性矩阵
            </button>
          )}
        </div>
      ) : null}
    </section>
  )
}
