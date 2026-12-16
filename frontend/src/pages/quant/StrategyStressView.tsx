import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Grid3X3, ShieldAlert, XCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  getCrossAssetBreadthCounts,
  getCrossAssetHeatmapCells,
  getRegimeMap,
  type KnownVolRegimeLabel,
  type NormalizedHeatmapCell,
  type RegimePerformanceMetrics,
  regimeMatrixQuery,
} from '@/api/queries'
import {
  CHART_COLORS,
  DARK_HATCHED_NA_STYLE,
  darkDivergingCellStyle,
  darkEs95CellStyle,
  darkSessionCountCellStyle,
} from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { Disclosure, KpiMetric, MethodNote, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  CRISIS_WINDOW_LABELS,
  fmtFracAsPct,
  fmtPctVal,
  fmtPpVal,
  type ParsedCrisisAnatomyRow,
  type ParsedStrategyReport,
  STRATEGY_MIN_BREAKEVEN_MULT,
} from './quantHelpers'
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
type WaterfallScaleMode = 'linear' | 'zoom_drag'

const METRIC_OPTIONS: readonly SegmentedOption<HeatmapMetricKey>[] = [
  { value: 'ann_active_pp', label: '年化超额' },
  { value: 'hac_sharpe', label: 'HAC 夏普' },
  { value: 'hist_es_95_pct', label: 'ES95 尾险' },
  { value: 'n_sessions', label: '样本数' },
]
const WF_SCALE_OPTIONS: readonly SegmentedOption<WaterfallScaleMode>[] = [
  { value: 'linear', label: '全量瀑布' },
  { value: 'zoom_drag', label: '摩擦放大镜 (bps)' },
]
const SHORT_CRISIS_LABELS: Record<string, string> = {
  DOTCOM_2000: '2000 科网',
  GFC_2008: '2008 GFC',
  EURO_DEBT_2011: '2011 欧债',
  QT_2018Q4: '2018Q4',
  COVID_2020: '2020 疫情',
  RATE_SHOCK_2022: '2022 加息',
}

function metricColorStyle(metric: HeatmapMetricKey, value: number | null) {
  if (!isFiniteNum(value)) return {}
  if (metric === 'ann_active_pp') return darkDivergingCellStyle(value, 10)
  if (metric === 'hac_sharpe') return darkDivergingCellStyle(value, 1.5)
  if (metric === 'hist_es_95_pct') return darkEs95CellStyle(value, 6)
  return darkSessionCountCellStyle(value, 1000)
}

function readMetricVal(row: RegimePerformanceMetrics | NormalizedHeatmapCell | undefined, metric: HeatmapMetricKey): number | null {
  if (!row) return null
  if (metric === 'n_sessions') return isFiniteNum(row.n_sessions) ? row.n_sessions : null
  if (row.low_sample) return null
  return isFiniteNum(row[metric]) ? row[metric]! : null
}

function fmtMetricVal(metric: HeatmapMetricKey, value: number | null): string {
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
  const [expandedKey, setExpandedKey] = useState<string | null>(null)

  const enabled = (strategyId != null && strategyId > 0) || (eventId != null && eventId > 0)
  const targetKey = strategyId && strategyId > 0 ? `s:${strategyId}` : eventId && eventId > 0 ? `e:${eventId}` : ''
  const crossRequested = Boolean(targetKey) && expandedKey === targetKey

  const query = useQuery({ ...regimeMatrixQuery({ strategyId, eventId, includeCrossAsset: false }), enabled })
  const data = query.data
  const crossQuery = useQuery({
    ...regimeMatrixQuery({ strategyId, eventId, includeCrossAsset: true }),
    enabled: enabled && crossRequested && data?.cross_asset == null,
  })

  const stability = data?.stability ?? null
  const crossAsset = data?.cross_asset ?? (crossRequested ? crossQuery.data?.cross_asset ?? null : null)
  const regimeMap = useMemo(() => getRegimeMap(stability), [stability])
  const heatmapCells = useMemo(() => getCrossAssetHeatmapCells(crossAsset), [crossAsset])
  const cellIndex = useMemo(() => new Map(heatmapCells.map((c) => [`${c.asset_class}::${c.regime}`, c])), [heatmapCells])

  const { assetClasses, omittedCount } = useMemo(() => {
    const present = new Set(heatmapCells.map((c) => c.asset_class))
    const ordered = [...CANONICAL_ASSET_CLASSES.filter((ac) => present.has(ac)), ...Array.from(present).filter((ac) => !CANONICAL_ASSET_CLASSES.includes(ac as never))]
    const visible = ordered.filter((ac) => {
      const s = crossAsset?.asset_class_summaries?.[ac]
      if (s && typeof s.n_valid_assets === 'number' && s.n_valid_assets === 0) return false
      return VOL_REGIME_ORDER.some((reg) => {
        const c = cellIndex.get(`${ac}::${reg}`)
        return c && !c.low_sample && (isFiniteNum(c.ann_active_pp) || isFiniteNum(c.hac_sharpe) || isFiniteNum(c.hist_es_95_pct))
      })
    })
    return { assetClasses: visible, omittedCount: ordered.length - visible.length }
  }, [cellIndex, crossAsset?.asset_class_summaries, heatmapCells])

  if (!enabled) return null
  if (query.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label="波动率分期稳定性热力图加载中" className="rounded-lg border border-border bg-surface p-4 text-xs text-secondary">
        <div className="font-semibold text-primary">因果波动率分期稳定性（4 态 Regime）· 加载中…</div>
        <div className="mt-3 grid grid-cols-2 gap-2.5 lg:grid-cols-4">{VOL_REGIME_ORDER.map((k) => <div key={k} className="h-24 animate-pulse rounded bg-elevated" />)}</div>
      </div>
    )
  }

  const defaultCli = cliHint ?? (strategyId ? `tb math regime-matrix --strategy ${strategyId}` : `tb math regime-matrix --event ${eventId ?? '<id>'}`)
  if (query.isError || !data || (!stability && !crossAsset)) {
    return (
      <section aria-label="波动率分期稳定性热力图" className="flex flex-col gap-1.5 rounded-lg border border-dashed border-border-strong bg-surface p-4 text-xs text-secondary">
        <span className="text-table font-semibold text-primary">因果波动率分期稳定性（4 态 Regime）</span>
        <p>暂无波动率分期稳定性数据（只读审计 · CLI: <code className="font-mono text-primary">{defaultCli}</code>）。</p>
      </section>
    )
  }

  const splitMeta = SPLIT_MODE_META[data.split] ?? SPLIT_MODE_META.dev_only
  const worstMeta = stability?.worst_regime_key && stability.worst_regime_key in VOL_REGIME_META ? VOL_REGIME_META[stability.worst_regime_key as KnownVolRegimeLabel] : null
  const breadth = getCrossAssetBreadthCounts(crossAsset)

  return (
    <section aria-label="波动率分期稳定性热力图" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-primary">
            <Grid3X3 className="h-4 w-4 text-info" aria-hidden="true" />
            <span>因果波动率分期稳定性（4 态 Regime）</span>
          </h3>
          <StatusBadge tone={data.split === 'full_unsealed' ? 'pos' : 'info'}>{splitMeta.label}</StatusBadge>
          {data.basis && <StatusBadge tone="neutral">口径 {data.basis}</StatusBadge>}
          {stability?.regime_concentration_flag && <StatusBadge tone="warn">单一波动期依赖警示</StatusBadge>}
          {crossAsset?.overfit_to_single_asset_flag && <StatusBadge tone="neg">单品种过拟合警示</StatusBadge>}
          <MethodNote label="口径" title="严格因果波动率分层">
            <p>交易日 t 的波动率分期严格由 ≤ t-1 历史滚动分位判定（低波/常态/高波/危机），低样本单元（low_sample=true）统一暗纹斜线标注 N/A。</p>
          </MethodNote>
        </div>
        <Segmented ariaLabel="热力图指标切换" value={metric} options={METRIC_OPTIONS} onChange={setMetric} size="xs" />
      </div>

      {stability && (
        <div className="flex flex-col gap-2.5">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded border border-border bg-elevated px-3 py-2 text-xs text-secondary tabular-nums">
            <span>覆盖 <strong className="font-mono text-primary">{stability.covered_regimes}/4</strong></span>
            <span>正超额 <strong className="font-mono text-primary">{stability.positive_regimes_count}/4</strong></span>
            <span>离散度 <strong className="font-mono text-primary">{fmtFinitePp(stability.regime_active_dispersion, 2, false)}</strong></span>
            <span>最弱 <strong className="font-mono text-primary">{worstMeta?.shortLabel ?? stability.worst_regime_key ?? '—'} ({fmtFinitePp(stability.worst_regime_active_pp, 2, true)})</strong></span>
            <span>危机尾部 <strong className="font-mono text-primary">{fmtFinitePp(stability.crisis_tail_alpha_pp, 2, true)}</strong></span>
          </div>

          <div role="region" aria-label="四态波动率分期明细" className="grid grid-cols-2 gap-2.5 lg:grid-cols-4 tabular-nums">
            {VOL_REGIME_ORDER.map((regKey) => {
              const regMeta = VOL_REGIME_META[regKey]
              const row = regimeMap[regKey]
              const val = readMetricVal(row, metric)
              const isNa = metric !== 'n_sessions' && (!row || row.low_sample || !isFiniteNum(val))
              return (
                <article
                  key={regKey}
                  aria-label={`分期 ${regMeta.label}`}
                  data-regime={regKey}
                  data-low-sample={row?.low_sample ? 'true' : 'false'}
                  style={isNa ? DARK_HATCHED_NA_STYLE : metricColorStyle(metric, val)}
                  className={cn('flex flex-col justify-between gap-2 rounded-lg border p-3', isNa ? 'border-dashed border-border-strong text-muted' : 'border-white/10')}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                      <span aria-hidden="true" className={cn('h-2 w-2 rounded-full', regMeta.dot)} />
                      <span>{regMeta.label}</span>
                    </span>
                    {row?.low_sample && <span className="rounded border border-border bg-canvas/85 px-1.5 py-0 text-xs text-secondary">低样本</span>}
                  </div>
                  <div className="font-mono text-lg font-semibold tracking-tight">{isNa ? 'N/A' : fmtMetricVal(metric, val)}</div>
                  <dl className="grid grid-cols-2 gap-x-2 gap-y-1 rounded border border-white/10 bg-canvas/80 px-2.5 py-1.5 text-xs text-primary">
                    <div><dt className="text-muted">样本</dt><dd className="font-mono">{row ? `${row.n_sessions}日 (${fmtFinitePct(row.pct_of_sample, 0)})` : '—'}</dd></div>
                    <div><dt className="text-muted">CAGR 贡献</dt><dd className="font-mono">{row?.low_sample ? 'N/A' : fmtFinitePp(row?.cagr_contrib_pp, 1, true)}</dd></div>
                    <div><dt className="text-muted">年化收益</dt><dd className="font-mono">{row?.low_sample ? 'N/A' : fmtFinitePct(row?.ann_return_pct, 1, true)}</dd></div>
                    <div><dt className="text-muted">ES95 / 夏普</dt><dd className="font-mono">{row?.low_sample ? 'N/A' : `${fmtEs95Loss(row?.hist_es_95_pct, 1)} / ${fmtFiniteFixed(row?.hac_sharpe, 2, true)}`}</dd></div>
                  </dl>
                </article>
              )
            })}
          </div>
        </div>
      )}

      {crossAsset ? (
        <div role="region" aria-label="跨资产与波动分期二维热力矩阵" className="flex flex-col gap-2.5 border-t border-border pt-3">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs tabular-nums">
            <span className="font-semibold text-primary">跨资产大类 × 波动分期</span>
            <StatusBadge tone="neutral">有效独立资产数 N_eff = {fmtFiniteFixed(crossAsset.effective_independent_assets, 2)}</StatusBadge>
            <span className="text-secondary">正超额资产 <strong className="font-mono text-primary">{breadth.positiveAssets ?? '—'}/{breadth.totalAssets ?? '—'}</strong></span>
            <span className="text-secondary">正超额大类 <strong className="font-mono text-primary">{breadth.positiveClasses ?? '—'}/{breadth.totalClasses ?? '—'}</strong></span>
            <span className="text-secondary">中位超额 <strong className="font-mono text-primary">{fmtFinitePp(crossAsset.cross_asset_median_active_pp, 2, true)}</strong></span>
            {omittedCount > 0 && <span className="text-muted">· 已隐藏 {omittedCount} 个无有效样本大类</span>}
          </div>
          {assetClasses.length > 0 ? (
            <>
              <div className="overflow-x-auto">
                <table className="w-full border-separate border-spacing-1 text-xs tabular-nums">
                  <thead>
                    <tr className="text-secondary">
                      <th className="w-32 px-2 py-1 text-left font-medium">资产大类</th>
                      {VOL_REGIME_ORDER.map((r) => <th key={r} className="px-2 py-1 text-center font-medium">{VOL_REGIME_META[r].label}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {assetClasses.map((ac) => (
                      <tr key={ac}>
                        <th scope="row" className="px-2 py-1 text-left font-medium text-primary">{formatAssetClassLabel(ac)}</th>
                        {VOL_REGIME_ORDER.map((regKey) => {
                          const cell = cellIndex.get(`${ac}::${regKey}`)
                          const val = readMetricVal(cell, metric)
                          const isNa = metric !== 'n_sessions' && (!cell || cell.low_sample || !isFiniteNum(val))
                          return (
                            <td key={`${ac}-${regKey}`} className="p-0">
                              <button
                                type="button"
                                data-cell={`${ac}:${regKey}`}
                                data-na={isNa ? 'true' : 'false'}
                                onMouseEnter={() => setHoveredCell(cell ?? null)}
                                onFocus={() => setHoveredCell(cell ?? null)}
                                onClick={() => setHoveredCell(cell ?? null)}
                                title={
                                  cell
                                    ? `${formatAssetClassLabel(ac)} × ${VOL_REGIME_META[regKey].shortLabel}${cell.low_sample ? '（低样本）' : ''}：样本 ${cell.n_sessions}日 · 超额 ${cell.low_sample ? 'N/A' : fmtFinitePp(cell.ann_active_pp, 2, true)} · 夏普 ${cell.low_sample ? 'N/A' : fmtFiniteFixed(cell.hac_sharpe, 2, true)} · ES95 ${cell.low_sample ? 'N/A' : fmtEs95Loss(cell.hist_es_95_pct, 2)}`
                                    : `${formatAssetClassLabel(ac)} × ${VOL_REGIME_META[regKey].shortLabel}：N/A`
                                }
                                style={isNa ? DARK_HATCHED_NA_STYLE : metricColorStyle(metric, val)}
                                className={cn('flex h-9 w-full items-center justify-center rounded border font-mono text-xs font-medium', isNa ? 'border-dashed border-border-strong text-muted' : 'border-white/10', hoveredCell?.asset_class === ac && hoveredCell?.regime === regKey && 'ring-1 ring-sky-400')}
                              >
                                {isNa ? 'N/A' : fmtMetricVal(metric, val)}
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
                <div role="status" aria-live="polite" className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-elevated px-3 py-1.5 text-xs text-secondary tabular-nums">
                  <span className="font-medium text-primary">{formatAssetClassLabel(hoveredCell.asset_class)} × {VOL_REGIME_META[hoveredCell.regime]?.label ?? hoveredCell.regime}{hoveredCell.low_sample && '（低样本）'}</span>
                  <span className="font-mono">样本 {hoveredCell.n_sessions}日 · 超额 {hoveredCell.low_sample ? 'N/A' : fmtFinitePp(hoveredCell.ann_active_pp, 2, true)} · 夏普 {hoveredCell.low_sample ? 'N/A' : fmtFiniteFixed(hoveredCell.hac_sharpe, 2, true)} · ES95 {hoveredCell.low_sample ? 'N/A' : fmtEs95Loss(hoveredCell.hist_es_95_pct, 2)}</span>
                </div>
              )}
            </>
          ) : (
            <p className="rounded border border-dashed border-border p-3 text-center text-secondary">暂无跨资产大类热力单元数据。</p>
          )}
        </div>
      ) : strategyId && strategyId > 0 ? (
        <div role="region" aria-label="跨资产稳健性按需扫描" className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3 text-xs">
          <div className="flex flex-col gap-0.5">
            <span className="font-semibold text-primary">跨资产大类 × 波动分期二维热力矩阵</span>
            <span className="text-secondary">
              {crossQuery.isFetching ? '正在按需计算多资产克隆回测…' : crossQuery.isError ? '跨资产矩阵读取失败。' : crossRequested && crossQuery.isSuccess ? '当前策略暂无跨资产泛化单元（仅单标的策略支持克隆扫描）。' : '按需加载多资产克隆回测与有效独立资产数 N_eff。'}
            </span>
          </div>
          {!crossRequested && (
            <button type="button" onClick={() => setExpandedKey(targetKey)} className="rounded border border-sky-400/40 bg-sky-500/12 px-3 py-1 text-xs font-medium text-info hover:bg-sky-500/20">
              展开跨资产稳健性矩阵
            </button>
          )}
        </div>
      ) : null}
    </section>
  )
}

export function StrategyCrisisTable({ rows }: { rows: ParsedCrisisAnatomyRow[] }) {
  const [showAllCols, setShowAllCols] = useState(false)
  const [tip, setTip] = useState<SvgTooltipState | null>(null)
  if (rows.length === 0) {
    return <section aria-label="逐轮危机解剖表" className="rounded-lg border border-dashed border-border-strong bg-surface p-5 text-center text-xs text-secondary">尚无逐轮危机解剖数据（请先运行策略探索试验）。</section>
  }

  const hasSynthetic = rows.some((r) => r.synthetic_tr)
  const covered = rows.filter((r) => r.covered && (r.mdd_a_pct != null || r.mdd_b_pct != null || r.mdd_strat_pct != null))

  return (
    <section aria-label="逐轮危机解剖表" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-sm font-semibold text-primary">6 窗逐轮危机解剖（Stage B 含摩擦）</h3>
        </div>
        <button type="button" onClick={() => setShowAllCols((v) => !v)} className="rounded border border-border bg-elevated px-2.5 py-1 text-xs text-secondary hover:text-primary">
          {showAllCols ? '精简 6 列视图' : '展开全部 11 列'}
        </button>
      </div>

      {hasSynthetic && (
        <div role="note" className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-warn">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>标记 <code className="font-mono font-semibold">synthetic_tr</code> 的行含 1993 年前 Shiller 摊销全收益背景，<strong>仅作历史解剖展示，严禁计入 Stage B、OOS 或晋升裁决</strong>。</span>
        </div>
      )}

      {covered.length > 0 && (
        <figure className="flex flex-col gap-2 rounded-md border border-border bg-canvas p-3">
          <figcaption className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="font-medium text-primary">危机最大回撤横向对比（柱越矮 = 抗跌保护越强）</span>
            <div className="flex flex-wrap items-center gap-3 text-secondary">
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.benchA }} />Bench A</span>
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.benchB }} />Bench B</span>
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.pos }} />策略 ≤ Bench B</span>
              <span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-xs" style={{ backgroundColor: CHART_COLORS.neg }} />策略 &gt; Bench B</span>
            </div>
          </figcaption>
          <ResponsiveSvgChart height={216} defaultWidth={760} ariaLabel="6 窗危机最大回撤分组对比柱图" tooltip={tip}>
            {({ width, height }) => {
              const padL = 48; const padR = 16; const padT = 24; const padB = 30
              const plotW = Math.max(120, width - padL - padR); const plotH = Math.max(60, height - padT - padB)
              const maxMdd = Math.max(20, ...covered.flatMap((r) => [Math.abs(r.mdd_a_pct ?? 0), Math.abs(r.mdd_b_pct ?? 0), Math.abs(r.mdd_strat_pct ?? 0)]))
              const yCap = Math.min(100, Math.ceil(maxMdd / 10) * 10 + 5)
              const toY = (m: number) => padT + (1 - Math.min(yCap, m) / yCap) * plotH
              const groupW = plotW / covered.length
              const barW = Math.min(26, Math.max(10, (groupW - 18) / 3))
              return (
                <>
                  {[0, 0.25, 0.5, 0.75, 1].map((t) => {
                    const v = yCap * t; const y = toY(v)
                    return (
                      <g key={t}>
                        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={t === 0 ? CHART_COLORS.gridStrong : CHART_COLORS.gridHorz} strokeWidth="1" />
                        <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="12" fill={CHART_COLORS.axisText}>{v === 0 ? '0%' : `-${v.toFixed(0)}%`}</text>
                      </g>
                    )
                  })}
                  {covered.map((row, idx) => {
                    const gx = padL + idx * groupW + groupW / 2
                    const mA = row.mdd_a_pct != null ? Math.abs(row.mdd_a_pct) : null
                    const mB = row.mdd_b_pct != null ? Math.abs(row.mdd_b_pct) : null
                    const mS = row.mdd_strat_pct != null ? Math.abs(row.mdd_strat_pct) : null
                    const stratColor = mB != null && mS != null && mS > mB ? CHART_COLORS.neg : CHART_COLORS.pos
                    const defs = [
                      { k: 'a', v: mA, c: CHART_COLORS.benchA, off: -barW - 2 },
                      { k: 'b', v: mB, c: CHART_COLORS.benchB, off: 0 },
                      { k: 's', v: mS, c: stratColor, off: barW + 2 },
                    ]
                    return (
                      <g
                        key={row.crisis_key}
                        onMouseEnter={() => setTip({ x: gx, y: padT + 20, content: <div className="space-y-0.5"><div className="font-semibold">{CRISIS_WINDOW_LABELS[row.crisis_key] ?? row.crisis_key}</div><div>策略 {mS != null ? `-${mS.toFixed(1)}%` : '—'} · Bench B {mB != null ? `-${mB.toFixed(1)}%` : '—'}</div><div>Bench A {mA != null ? `-${mA.toFixed(1)}%` : '—'} · 少跌 {fmtPpVal(row.less_dd_pp, 1, true)}</div></div> })}
                        onMouseLeave={() => setTip(null)}
                      >
                        {defs.map((b) => {
                          if (b.v == null) return null
                          const y = toY(b.v); const bx = gx + b.off - barW / 2
                          return (
                            <g key={b.k}>
                              <rect x={bx} y={y} width={barW} height={Math.max(2, padT + plotH - y)} rx={2} fill={b.c} fillOpacity={b.k === 's' ? 0.92 : 0.72} />
                              {b.k === 's' && <text x={bx + barW / 2} y={Math.max(14, y - 5)} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fontWeight="600" fill={stratColor}>-{b.v.toFixed(0)}%</text>}
                            </g>
                          )
                        })}
                        <text x={gx} y={height - 8} textAnchor="middle" fontSize="12" fill={CHART_COLORS.labelText}>{SHORT_CRISIS_LABELS[row.crisis_key] ?? row.crisis_key}</text>
                      </g>
                    )
                  })}
                </>
              )
            }}
          </ResponsiveSvgChart>
        </figure>
      )}

      <div className="overflow-x-auto">
        <table className="w-full text-table tabular-nums">
          <thead className="border-b border-border bg-elevated text-xs text-secondary">
            <tr>
              <th className="px-3 py-2 text-left font-medium">危机窗口</th>
              {showAllCols && <th className="px-2 py-2 text-right font-medium">交易日</th>}
              <th className="px-2 py-2 text-right font-medium">Bench A 回撤</th>
              <th className="px-2 py-2 text-right font-medium">Bench B 回撤</th>
              <th className="px-2 py-2 text-right font-medium">策略回撤 (B)</th>
              <th className="px-2 py-2 text-right font-medium">少跌 (pp)</th>
              <th className="px-3 py-2 text-right font-medium">减仓 / 回补</th>
              {showAllCols && <th className="px-2 py-2 text-right font-medium">领先/滞后</th>}
              {showAllCols && <th className="px-2 py-2 text-right font-medium">假信号 / 磨损</th>}
              {showAllCols && <th className="px-3 py-2 text-right font-medium">10% 熊段</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.crisis_key} className={cn('border-b border-border last:border-b-0 hover:bg-hover/40', !row.covered && 'opacity-60')}>
                <td className="px-3 py-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-medium text-primary">{CRISIS_WINDOW_LABELS[row.crisis_key] ?? row.crisis_key}</span>
                    {row.synthetic_tr && <StatusBadge tone="warn">synthetic_tr</StatusBadge>}
                  </div>
                  <div className="font-mono text-xs text-muted">{row.start_date} ~ {row.end_date}</div>
                </td>
                {showAllCols && <td className="px-2 py-2 text-right font-mono text-secondary">{row.covered ? `${row.n_sessions}d` : '未覆盖'}</td>}
                <td className="px-2 py-2 text-right font-mono text-neg">{row.mdd_a_pct != null ? `-${fmtPctVal(row.mdd_a_pct, 1)}` : '—'}</td>
                <td className="px-2 py-2 text-right font-mono text-secondary">{row.mdd_b_pct != null ? `-${fmtPctVal(row.mdd_b_pct, 1)}` : '—'}</td>
                <td className="px-2 py-2 text-right font-mono font-semibold text-primary">{row.mdd_strat_pct != null ? `-${fmtPctVal(row.mdd_strat_pct, 1)}` : '—'}</td>
                <td className={cn('px-2 py-2 text-right font-mono font-medium', row.less_dd_pp == null ? 'text-muted' : row.less_dd_pp > 0 ? 'text-pos' : 'text-neg')}>
                  {row.less_dd_pp != null ? fmtPpVal(row.less_dd_pp, 1, true) : '—'}
                </td>
                <td className="px-3 py-2 text-right whitespace-nowrap">
                  <div className="inline-flex items-center gap-1.5">
                    {row.triggered == null ? <span className="text-muted">—</span> : <StatusBadge tone={row.triggered ? 'pos' : 'neutral'}>{row.triggered ? '已减仓' : '未触发'}</StatusBadge>}
                    <span className="font-mono text-xs text-secondary">{row.recovery_sessions != null ? `${row.recovery_sessions}d` : row.recovery_censored ? '截尾' : '—'}</span>
                  </div>
                </td>
                {showAllCols && <td className="px-2 py-2 text-right font-mono text-secondary">{row.lead_lag_sessions == null ? '—' : `${row.lead_lag_sessions > 0 ? '+' : ''}${row.lead_lag_sessions}d`}</td>}
                {showAllCols && <td className="px-2 py-2 text-right font-mono text-secondary">{row.covered ? `${row.false_signal_count}次 (${fmtPpVal(row.whipsaw_drag_pp, 1, true)})` : '—'}</td>}
                {showAllCols && <td className="px-3 py-2 text-right font-mono text-secondary">{row.covered ? row.n_bear_episodes : '—'}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function StrategyRealityGapPanel({ report, definition }: { report: ParsedStrategyReport | null; definition?: Record<string, unknown> | null }) {
  const [scaleMode, setScaleMode] = useState<WaterfallScaleMode>('linear')
  if (!report?.reality_gap_dev) {
    return <section aria-label="Stage A 与 Stage B 及 Reality Gap" className="rounded-lg border border-dashed border-border-strong bg-surface p-5 text-center text-xs text-secondary">尚未运行策略探索试验，无法展示 Reality Gap 摩擦瀑布。</section>
  }

  const rg = report.reality_gap_dev
  const ar = rg.arithmetic
  const co = rg.compounded
  const ex = (definition?.execution as Record<string, unknown> | undefined) ?? {}
  const stageA = ar.ann_252_a * 100
  const comm = ar.ann_252_commission * 100
  const spread = ar.ann_252_spread * 100
  const slip = ar.ann_252_slippage * 100
  const stageB = ar.ann_252_b * 100
  const totalDrag = comm + spread + slip
  const totalBps = totalDrag * 100
  const residualOk = Math.abs(ar.arithmetic_residual) <= 1e-12

  const beLabel = report.breakeven_drawdown
    ? `≥ ${report.breakeven_drawdown.lower_bound_multiplier.toFixed(2)}×`
    : report.breakeven_linear?.status === 'unbounded_non_positive_net_cost'
      ? '∞'
      : report.breakeven_linear?.multiplier != null
        ? `${report.breakeven_linear.multiplier.toFixed(2)}×`
        : '不可保本'

  const afterComm = stageA - comm
  const afterSpread = afterComm - spread
  const bars = [
    { key: 'a', label: 'Stage A', top: Math.max(0, stageA), bot: Math.min(0, stageA), text: fmtPctVal(stageA, 2, true), fill: CHART_COLORS.stageA, total: true },
    { key: 'c', label: '佣金', top: Math.max(stageA, afterComm), bot: Math.min(stageA, afterComm), text: `-${(comm * 100).toFixed(1)}bp`, fill: '#FBBF24', total: false },
    { key: 'sp', label: '半点差', top: Math.max(afterComm, afterSpread), bot: Math.min(afterComm, afterSpread), text: `-${(spread * 100).toFixed(1)}bp`, fill: '#FB923C', total: false },
    { key: 'sl', label: '滑点', top: Math.max(afterSpread, stageB), bot: Math.min(afterSpread, stageB), text: `-${(slip * 100).toFixed(1)}bp`, fill: CHART_COLORS.neg, total: false },
    { key: 'b', label: 'Stage B', top: Math.max(0, stageB), bot: Math.min(0, stageB), text: fmtPctVal(stageB, 2, true), fill: stageB >= 0 ? CHART_COLORS.stageB : CHART_COLORS.neg, total: true },
  ]
  const dragItems = [
    { key: 'c', label: '佣金 (Commission)', bps: comm * 100, color: '#FBBF24' },
    { key: 'sp', label: '半点差 (Half-Spread)', bps: spread * 100, color: '#FB923C' },
    { key: 'sl', label: '滑点 (Slippage)', bps: slip * 100, color: CHART_COLORS.neg },
  ]
  const yMin = Math.min(0, stageA, stageB) - Math.max(0.8, Math.abs(stageA - stageB) * 0.25)
  const yMax = Math.max(0.5, stageA, stageB) + Math.max(0.8, Math.abs(stageA) * 0.2)

  return (
    <section aria-label="Stage A 与 Stage B 及 Reality Gap" className="flex flex-col gap-3 rounded-lg border border-border bg-surface p-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-primary">Reality Gap 摩擦磨损瀑布（同权重 w_t）</h3>
          <StatusBadge tone={residualOk ? 'pos' : 'neg'}>残差 {ar.arithmetic_residual.toExponential(1)}</StatusBadge>
        </div>
        <Segmented ariaLabel="瀑布图比例切换" value={scaleMode} options={WF_SCALE_OPTIONS} onChange={setScaleMode} size="xs" />
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="复利净值 A → B" value={`${co.final_equity_a.toFixed(2)}× → ${co.final_equity_b.toFixed(2)}×`} valueClassName="text-heading font-mono" meta={`对数差 ${fmtFracAsPct(co.log_gap, 2)}`} />
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="年化摩擦总磨损" value={`-${totalBps.toFixed(1)} bps`} valueClassName="text-heading font-mono text-warn" meta={`-${totalDrag.toFixed(2)} pp/yr`} />
        <KpiMetric className="rounded-md border border-border bg-elevated p-3" label="年化双边换手" value={`${rg.annualized_turnover.toFixed(2)}×/yr`} valueClassName="text-heading font-mono" meta={`Dev 总换手 ${rg.total_turnover.toFixed(2)}×`} />
        <KpiMetric
          className="rounded-md border border-border bg-elevated p-3"
          label={`保本摩擦倍数 (≥${STRATEGY_MIN_BREAKEVEN_MULT.toFixed(1)}×)`}
          value={beLabel}
          valueClassName={cn('text-heading font-mono', report.breakeven_pass ? 'text-pos' : 'text-neg')}
          delta={report.breakeven_pass ? <CheckCircle2 className="h-4 w-4 text-pos" /> : <XCircle className="h-4 w-4 text-neg" />}
          meta={
            report.breakeven_drawdown?.first_failing_multiplier != null
              ? `首次失效于 ${report.breakeven_drawdown.first_failing_multiplier.toFixed(2)}×`
              : typeof ex.commission_bps === 'number'
                ? `佣${ex.commission_bps}/差${String(ex.spread_bps ?? 0)}/滑${String(ex.slippage_bps ?? 0)}bps`
                : '单引擎同权重'
          }
        />
      </div>

      {scaleMode === 'linear' ? (
        <div className="rounded-md border border-border bg-canvas p-3">
          <ResponsiveSvgChart height={212} defaultWidth={680} ariaLabel="Reality Gap 算术瀑布图">
            {({ width, height }) => {
              const padT = 28; const padB = 30; const plotH = Math.max(40, height - padT - padB)
              const toY = (v: number) => padT + ((yMax - v) / Math.max(1e-6, yMax - yMin)) * plotH
              const colW = (width - 36) / bars.length
              const barW = Math.min(72, Math.max(30, colW * 0.54))
              return (
                <>
                  <line x1={12} x2={width - 12} y1={toY(0)} y2={toY(0)} stroke={CHART_COLORS.gridStrong} strokeDasharray="3 3" strokeWidth={1} />
                  {bars.map((b, idx) => {
                    const cx = 18 + idx * colW + colW / 2
                    const yTop = toY(b.top); const yBot = toY(b.bot)
                    const labelY = !b.total && yBot - yTop < 16 ? Math.max(14, yTop - 8 - (idx % 2) * 14) : Math.max(14, yTop - 8)
                    return (
                      <g key={b.key}>
                        <rect x={cx - barW / 2} y={yTop} width={barW} height={Math.max(4, yBot - yTop)} rx={3} fill={b.fill} fillOpacity={0.88} />
                        <text x={cx} y={labelY} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fontWeight={b.total ? '600' : '500'} fill={CHART_COLORS.primaryText}>{b.text}</text>
                        <text x={cx} y={height - 8} textAnchor="middle" fontSize="12" fill={CHART_COLORS.axisText}>{b.label}</text>
                      </g>
                    )
                  })}
                </>
              )
            }}
          </ResponsiveSvgChart>
        </div>
      ) : (
        <div className="flex flex-col gap-2.5 rounded-md border border-border bg-canvas p-3">
          {dragItems.map((it) => (
            <div key={it.key} className="grid grid-cols-[150px_minmax(0,1fr)_90px] items-center gap-3 text-xs tabular-nums">
              <span className="text-secondary">{it.label}</span>
              <div className="h-3 overflow-hidden rounded bg-elevated">
                <div className="h-full rounded" style={{ width: `${Math.max(2, totalBps > 0 ? (it.bps / totalBps) * 100 : 0)}%`, backgroundColor: it.color }} />
              </div>
              <span className="text-right font-mono font-semibold text-primary">-{it.bps.toFixed(1)} bps</span>
            </div>
          ))}
        </div>
      )}

      <Disclosure ariaLabel="算术精确拆解与基准对照折叠区" label="算术精确拆解与 Stage A/B 对照明细" summary={`样本 ${ar.n_return_sessions} 交易日 · Stage B CAGR ${fmtFracAsPct(co.cagr_b, 2, true)}`}>
        <div className="grid gap-3 p-3.5 text-xs sm:grid-cols-2 tabular-nums">
          <div className="space-y-1.5 font-mono">
            <div className="font-sans font-semibold text-primary">算术年化收益恒等式</div>
            <div className="flex justify-between text-secondary"><span>Stage A 无摩擦</span><span className="text-primary">{fmtPctVal(stageA, 2, true)}</span></div>
            <div className="flex justify-between text-secondary"><span>− 佣金 / 半点差 / 滑点</span><span className="text-warn">−{(comm * 100).toFixed(1)} / −{(spread * 100).toFixed(1)} / −{(slip * 100).toFixed(1)} bps</span></div>
            <div className="flex justify-between border-t border-border pt-1 text-secondary"><span>= Stage B 含摩擦</span><span className="font-semibold text-pos">{fmtPctVal(stageB, 2, true)}</span></div>
          </div>
          <div className="space-y-1.5 font-mono">
            <div className="font-sans font-semibold text-primary">复利 CAGR 与 Bench B 对照</div>
            <div className="flex justify-between text-secondary"><span>策略 Stage A / B</span><span className="text-primary">{fmtFracAsPct(co.cagr_a, 2, true)} / {fmtFracAsPct(co.cagr_b, 2, true)}</span></div>
            {report.dev_benchmark && (
              <div className="flex justify-between text-secondary"><span>Bench B Stage A / B</span><span className="text-primary">{fmtPctVal(report.dev_benchmark.cagr_b_stage_a_pct, 2, true)} / {fmtPctVal(report.dev_benchmark.cagr_b_stage_b_pct, 2, true)}</span></div>
            )}
          </div>
        </div>
      </Disclosure>
    </section>
  )
}

export function StrategyStressView({
  strategyId,
  strategyKey,
  report,
  definition,
}: {
  strategyId: number
  strategyKey: string
  report: ParsedStrategyReport | null
  definition?: Record<string, unknown> | null
}) {
  return (
    <div className="flex flex-col gap-3">
      <StrategyCrisisTable rows={report?.crisis_anatomy ?? []} />
      <VolRegimeHeatmapCard key={`regime-${strategyId}`} strategyId={strategyId} cliHint={`tb math regime-matrix --strategy ${strategyKey}`} />
      <StrategyRealityGapPanel report={report} definition={definition} />
    </div>
  )
}
