import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BarChart3, Grid3X3, ShieldAlert, SlidersHorizontal } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import { getRegimeMap, regimeMatrixQuery } from '@/api/queries'
import {
  CHART_COLORS,
  DARK_HATCHED_NA_STYLE,
  darkDivergingCellStyle,
} from '@/components/charts/chartTheme'
import { ResponsiveSvgChart, type SvgTooltipState } from '@/components/charts/ResponsiveSvgChart'
import { WarRoomSvgDefs } from '@/components/charts/warRoomSvg'
import { Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  CRISIS_WINDOW_LABELS,
  fmtPpVal,
  fmtPrimaryStat,
  type ParsedStrategyReport,
  STRATEGY_OBJECTIVE_META,
} from './quantHelpers'
import {
  fmtEs95Loss,
  fmtFiniteFixed,
  fmtFinitePct,
  fmtFinitePp,
  isFiniteNum,
  VOL_REGIME_META,
  VOL_REGIME_ORDER,
} from './v4QuantFormat'

type MiniRegimeMetric = 'ann_active_pp' | 'hac_sharpe' | 'ann_return_pct'

const MINI_REGIME_OPTIONS: readonly SegmentedOption<MiniRegimeMetric>[] = [
  { value: 'ann_active_pp', label: '超额' },
  { value: 'hac_sharpe', label: '夏普' },
  { value: 'ann_return_pct', label: '收益' },
]

const SHORT_CRISIS_LABELS: Record<string, string> = {
  DOTCOM_2000: '2000',
  GFC_2008: '2008',
  EURO_DEBT_2011: '2011',
  QT_2018Q4: '2018',
  COVID_2020: '2020',
  RATE_SHOCK_2022: '2022',
}

function shortParamLabel(paramPath: string): string {
  const parts = paramPath.split('.').filter(Boolean)
  if (parts.length <= 1) return paramPath
  return parts[parts.length - 1] ?? paramPath
}

function fmtCompactParamVal(v: number): string {
  return Number.isInteger(v) ? String(v) : Number(v.toFixed(2)).toString()
}

/**
 * 2×2 Multi-Backtest Visual Comparison Matrix placed directly below the Hero Tearsheet:
 * 1. 3-Fold Walk-Forward Comparison Bar Chart (Fold 1/2/3 Strategy vs Baseline)
 * 2. 6-Crisis MaxDD Grouped Replay Bar Chart (2000–2022 Strategy vs Bench B + redline)
 * 3. ±20% Parameter Plateau Horizontal Retention Bar Chart (w/ glowing ≥50% threshold line)
 * 4. 4-State Causal Vol Regime Heatmap (Low / Normal / High / Crisis visual tiles)
 */
export function BacktestComparisonMatrix({
  strategyId,
  report,
  maxTolerableDdPct,
  onOpenStressTab,
}: {
  strategyId: number
  report: ParsedStrategyReport | null
  maxTolerableDdPct?: number | null
  onOpenStressTab?: () => void
}) {
  return (
    <section
      aria-label="多维回测对比矩阵"
      className="grid grid-cols-1 gap-4 lg:grid-cols-2"
    >
      <WalkForwardBarsCard report={report} />
      <CrisisReplayBarsCard report={report} maxTolerableDdPct={maxTolerableDdPct} />
      <ParameterPlateauCard report={report} />
      <MiniVolRegimeHeatmapCard strategyId={strategyId} onOpenStressTab={onOpenStressTab} />
    </section>
  )
}

function WalkForwardBarsCard({ report }: { report: ParsedStrategyReport | null }) {
  const uid = useId().replace(/:/g, '')
  const [tip, setTip] = useState<SvgTooltipState | null>(null)
  const wf = report?.walk_forward ?? null
  const folds = wf?.folds ?? []
  const objEnum = report?.objective_enum ?? 'risk_adjusted'
  const objMeta = STRATEGY_OBJECTIVE_META[objEnum]
  const baselineStat = report?.stat_obs_stage_b ?? report?.stat_obs_stage_a ?? null

  return (
    <article
      aria-label="三折滚动外推对照图"
      className="tb-plate flex flex-col gap-3 rounded-xl p-4 text-xs"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <BarChart3 className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-table font-semibold text-primary">3 折滚动外推对照</h3>
        </div>
        {wf ? (
          <StatusBadge tone={wf.passed ? 'pos' : 'neg'}>
            {wf.passed_folds}/{Math.max(3, folds.length)} 折通过
          </StatusBadge>
        ) : (
          <StatusBadge tone="neutral">待运行</StatusBadge>
        )}
      </header>

      {folds.length === 0 ? (
        <div className="flex h-[204px] items-center justify-center rounded-lg border border-dashed border-border bg-canvas/60 text-xs text-muted">
          尚未完成样本内 3 折滚动外推检验
        </div>
      ) : (
        <div className="rounded-lg border border-border bg-canvas/85 p-2.5">
          <ResponsiveSvgChart height={204} defaultWidth={540} ariaLabel="3 折滚动外推分组柱状图" tooltip={tip}>
            {({ width, height }) => {
              const padL = 52
              const padR = 16
              const padT = 26
              const padB = 34
              const plotW = Math.max(120, width - padL - padR)
              const plotH = Math.max(60, height - padT - padB)
              const vals = [
                0,
                ...folds.map((f) => f.stat_stage_a).filter((v): v is number => isFiniteNum(v)),
                ...(isFiniteNum(baselineStat) ? [baselineStat] : []),
              ]
              const rawMin = Math.min(...vals)
              const rawMax = Math.max(...vals)
              const span = Math.max(objEnum === 'dip_buy' ? 0.02 : 0.4, rawMax - rawMin)
              const yMin = rawMin < 0 ? rawMin - span * 0.16 : 0
              const yMax = rawMax > 0 ? rawMax + span * 0.2 : span * 0.2
              const toY = (v: number) => padT + ((yMax - v) / Math.max(1e-6, yMax - yMin)) * plotH
              const zeroY = toY(0)

              const groupW = plotW / folds.length
              const barW = Math.min(34, Math.max(14, (groupW - 22) / 2))
              const fmtTick = (v: number) =>
                objEnum === 'dip_buy' ? `${(v * 100).toFixed(0)}pp` : v.toFixed(1)

              return (
                <>
                  <WarRoomSvgDefs prefix={uid} />
                  {[0, 0.5, 1].map((t) => {
                    const v = yMax - t * (yMax - yMin)
                    const y = toY(v)
                    return (
                      <g key={t}>
                        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={CHART_COLORS.gridHorz} strokeWidth="1" />
                        <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
                          {fmtTick(v)}
                        </text>
                      </g>
                    )
                  })}
                  <line x1={padL} x2={width - padR} y1={zeroY} y2={zeroY} stroke={CHART_COLORS.gridStrong} strokeWidth="1.2" />

                  {/* Bench B = 0 active reference vs Strategy Full-Dev Stage B reference line */}
                  {isFiniteNum(baselineStat) && (
                    <g>
                      <line
                        x1={padL}
                        x2={width - padR}
                        y1={toY(baselineStat)}
                        y2={toY(baselineStat)}
                        stroke={CHART_COLORS.info}
                        strokeDasharray="4 3"
                        strokeOpacity="0.65"
                        strokeWidth="1.2"
                      />
                      <text x={width - padR - 4} y={Math.max(padT + 10, toY(baselineStat) - 5)} textAnchor="end" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.info}>
                        全样本 {fmtPrimaryStat(baselineStat, objEnum)}
                      </text>
                    </g>
                  )}

                  {folds.map((f, idx) => {
                    const cx = padL + idx * groupW + groupW / 2
                    const stratVal = f.stat_stage_a
                    const isPass = f.status === 'pass'
                    const isFail = f.status === 'fail'
                    const stratColor = isPass ? CHART_COLORS.pos : isFail ? CHART_COLORS.neg : CHART_COLORS.benchA
                    const windowLabel =
                      f.start_date && f.end_date
                        ? `${f.start_date.slice(2, 4)}–${f.end_date.slice(2, 4)}`
                        : `F${f.fold_index}`
                    const barTop = isFiniteNum(stratVal) ? Math.min(zeroY, toY(stratVal)) : zeroY
                    const barBot = isFiniteNum(stratVal) ? Math.max(zeroY, toY(stratVal)) : zeroY
                    const stratX = cx - barW - 2
                    const benchX = cx + 2
                    const benchTop = isFiniteNum(baselineStat) ? Math.min(zeroY, toY(baselineStat)) : zeroY
                    const benchBot = isFiniteNum(baselineStat) ? Math.max(zeroY, toY(baselineStat)) : zeroY

                    return (
                      <g
                        key={f.fold_index}
                        data-wf-fold={String(f.fold_index)}
                        onMouseEnter={() =>
                          setTip({
                            x: cx,
                            y: Math.max(padT, barTop),
                            content: (
                              <div className="space-y-0.5">
                                <div className="font-semibold">
                                  第 {f.fold_index} 折 · {isPass ? '通过' : isFail ? '未通过' : '样本不足'}
                                </div>
                                <div className="font-mono text-secondary">
                                  {f.start_date ?? '—'} ~ {f.end_date ?? '—'} ({f.n_sessions}日)
                                </div>
                                <div className="font-mono">
                                  {objMeta.statLabel}：{fmtPrimaryStat(stratVal, objEnum)}
                                </div>
                              </div>
                            ),
                          })
                        }
                        onMouseLeave={() => setTip(null)}
                      >
                        {isFiniteNum(stratVal) && (
                          <>
                            <rect
                              x={stratX}
                              y={barTop}
                              width={barW}
                              height={Math.max(3, barBot - barTop)}
                              rx={3}
                              fill={stratColor}
                              fillOpacity={0.9}
                              filter={isPass ? `url(#${uid}-glow-emerald)` : undefined}
                            />
                            <text
                              x={stratX + barW / 2}
                              y={stratVal >= 0 ? Math.max(14, barTop - 6) : Math.min(height - padB + 12, barBot + 14)}
                              textAnchor="middle"
                              fontSize="12"
                              fontWeight="600"
                              fontFamily="ui-monospace, monospace"
                              fill={stratColor}
                            >
                              {objEnum === 'dip_buy' ? `${(stratVal * 100).toFixed(1)}` : stratVal.toFixed(2)}
                            </text>
                          </>
                        )}
                        {isFiniteNum(baselineStat) && (
                          <rect
                            x={benchX}
                            y={benchTop}
                            width={barW}
                            height={Math.max(3, benchBot - benchTop)}
                            rx={3}
                            fill={CHART_COLORS.benchB}
                            fillOpacity={0.42}
                          />
                        )}
                        <text x={cx} y={height - 10} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.labelText}>
                          F{f.fold_index} ({windowLabel})
                        </text>
                      </g>
                    )
                  })}
                </>
              )
            }}
          </ResponsiveSvgChart>
          <div className="mt-1 flex items-center justify-between px-1 text-xs text-muted">
            <div className="flex items-center gap-3">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs bg-emerald-400" />
                分折策略 ({objMeta.statLabel})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs bg-slate-400/50" />
                全样本基准参考
              </span>
            </div>
            <span className="font-mono">0 线 = Bench B 同暴露零超额</span>
          </div>
        </div>
      )}
    </article>
  )
}

function CrisisReplayBarsCard({
  report,
  maxTolerableDdPct,
}: {
  report: ParsedStrategyReport | null
  maxTolerableDdPct?: number | null
}) {
  const uid = useId().replace(/:/g, '')
  const [tip, setTip] = useState<SvgTooltipState | null>(null)
  const covered = useMemo(
    () =>
      (report?.crisis_anatomy ?? []).filter(
        (r) => r.covered && (r.mdd_b_pct != null || r.mdd_strat_pct != null),
      ),
    [report?.crisis_anatomy],
  )
  const beatenCount = covered.filter(
    (r) => r.mdd_strat_pct != null && r.mdd_b_pct != null && Math.abs(r.mdd_strat_pct) <= Math.abs(r.mdd_b_pct),
  ).length
  const redline = isFiniteNum(maxTolerableDdPct) && maxTolerableDdPct > 0 ? Math.min(100, maxTolerableDdPct) : null

  return (
    <article
      aria-label="六轮历史危机回撤对照图"
      className="tb-plate flex flex-col gap-3 rounded-xl p-4 text-xs"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-table font-semibold text-primary">6 轮危机最大回撤复盘</h3>
        </div>
        {covered.length > 0 ? (
          <StatusBadge tone={beatenCount === covered.length ? 'pos' : beatenCount >= Math.ceil(covered.length / 2) ? 'info' : 'warn'}>
            {beatenCount}/{covered.length} 轮优于基准
          </StatusBadge>
        ) : (
          <StatusBadge tone="neutral">暂无覆盖</StatusBadge>
        )}
      </header>

      {covered.length === 0 ? (
        <div className="flex h-[204px] items-center justify-center rounded-lg border border-dashed border-border bg-canvas/60 text-xs text-muted">
          尚未生成 6 轮危机回撤复盘数据
        </div>
      ) : (
        <div className="rounded-lg border border-border bg-canvas/85 p-2.5">
          <ResponsiveSvgChart height={204} defaultWidth={540} ariaLabel="6 轮危机最大回撤分组对比图" tooltip={tip}>
            {({ width, height }) => {
              const padL = 46
              const padR = 14
              const padT = 24
              const padB = 30
              const plotW = Math.max(120, width - padL - padR)
              const plotH = Math.max(60, height - padT - padB)
              const maxMdd = Math.max(
                20,
                redline ?? 0,
                ...covered.flatMap((r) => [Math.abs(r.mdd_b_pct ?? 0), Math.abs(r.mdd_strat_pct ?? 0)]),
              )
              const yCap = Math.min(100, Math.ceil((maxMdd * 1.12) / 10) * 10)
              const toY = (m: number) => padT + (1 - Math.min(yCap, m) / yCap) * plotH
              const groupW = plotW / covered.length
              const barW = Math.min(24, Math.max(10, (groupW - 14) / 2))

              return (
                <>
                  <WarRoomSvgDefs prefix={uid} />
                  {[0, 0.33, 0.67, 1].map((t) => {
                    const v = yCap * t
                    const y = toY(v)
                    return (
                      <g key={t}>
                        <line x1={padL} x2={width - padR} y1={y} y2={y} stroke={t === 0 ? CHART_COLORS.gridStrong : CHART_COLORS.gridHorz} strokeWidth="1" />
                        <text x={padL - 8} y={y + 4} textAnchor="end" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
                          {v === 0 ? '0%' : `-${v.toFixed(0)}%`}
                        </text>
                      </g>
                    )
                  })}

                  {redline != null && redline <= yCap && (
                    <g data-crisis-redline="true">
                      <line
                        x1={padL}
                        x2={width - padR}
                        y1={toY(redline)}
                        y2={toY(redline)}
                        stroke="#F43F5E"
                        strokeWidth="1.6"
                        strokeDasharray="5 4"
                        filter={`url(#${uid}-glow-rose)`}
                      />
                      <text x={width - padR - 4} y={Math.max(14, toY(redline) - 5)} textAnchor="end" fontSize="12" fontFamily="ui-monospace, monospace" fill="#FDA4AF">
                        红线 -{redline.toFixed(0)}%
                      </text>
                    </g>
                  )}

                  {covered.map((row, idx) => {
                    const gx = padL + idx * groupW + groupW / 2
                    const mB = row.mdd_b_pct != null ? Math.abs(row.mdd_b_pct) : null
                    const mS = row.mdd_strat_pct != null ? Math.abs(row.mdd_strat_pct) : null
                    const stratBetter = mB == null || mS == null || mS <= mB
                    const stratColor = stratBetter ? CHART_COLORS.pos : CHART_COLORS.neg

                    return (
                      <g
                        key={row.crisis_key}
                        data-crisis-bar={row.crisis_key}
                        onMouseEnter={() =>
                          setTip({
                            x: gx,
                            y: padT + 14,
                            content: (
                              <div className="space-y-0.5">
                                <div className="font-semibold">
                                  {CRISIS_WINDOW_LABELS[row.crisis_key] ?? row.crisis_key}
                                </div>
                                <div className="font-mono">
                                  策略 {mS != null ? `-${mS.toFixed(1)}%` : '—'} vs Bench B {mB != null ? `-${mB.toFixed(1)}%` : '—'}
                                </div>
                                <div className="font-mono text-secondary">
                                  少跌 {fmtPpVal(row.less_dd_pp, 1, true)} · 回补 {row.recovery_sessions != null ? `${row.recovery_sessions}日` : row.recovery_censored ? '截尾' : '—'}
                                </div>
                                {row.synthetic_tr && <div className="text-warn">含历史合成收益(仅参考)</div>}
                              </div>
                            ),
                          })
                        }
                        onMouseLeave={() => setTip(null)}
                      >
                        {mB != null && (
                          <rect
                            x={gx - barW - 1.5}
                            y={toY(mB)}
                            width={barW}
                            height={Math.max(2, padT + plotH - toY(mB))}
                            rx={2}
                            fill={CHART_COLORS.benchB}
                            fillOpacity={0.58}
                          />
                        )}
                        {mS != null && (
                          <>
                            <rect
                              x={gx + 1.5}
                              y={toY(mS)}
                              width={barW}
                              height={Math.max(2, padT + plotH - toY(mS))}
                              rx={2}
                              fill={stratColor}
                              fillOpacity={0.92}
                              filter={stratBetter ? `url(#${uid}-glow-emerald)` : undefined}
                            />
                            <text
                              x={gx + 1.5 + barW / 2}
                              y={Math.max(14, toY(mS) - 5)}
                              textAnchor="middle"
                              fontSize="12"
                              fontWeight="600"
                              fontFamily="ui-monospace, monospace"
                              fill={stratColor}
                            >
                              -{mS.toFixed(0)}%
                            </text>
                          </>
                        )}
                        <text x={gx} y={height - 8} textAnchor="middle" fontSize="12" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.labelText}>
                          {SHORT_CRISIS_LABELS[row.crisis_key] ?? row.crisis_key}
                        </text>
                      </g>
                    )
                  })}
                </>
              )
            }}
          </ResponsiveSvgChart>
          <div className="mt-1 flex items-center justify-between px-1 text-xs text-muted">
            <div className="flex items-center gap-3">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs bg-slate-400/60" />
                Bench B
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs bg-emerald-400" />
                策略抗跌 (≤ Bench B)
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-xs bg-rose-400" />
                弱于 Bench B
              </span>
            </div>
            <span>柱越矮保护越强</span>
          </div>
        </div>
      )}
    </article>
  )
}

function ParameterPlateauCard({ report }: { report: ParsedStrategyReport | null }) {
  const uid = useId().replace(/:/g, '')
  const [tip, setTip] = useState<SvgTooltipState | null>(null)
  const [showAll, setShowAll] = useState(false)
  const plateau = report?.plateau ?? null

  const sortedVariants = useMemo(() => {
    const raw = plateau?.variants ?? []
    return [...raw].sort((a, b) => (a.retention_ratio ?? -999) - (b.retention_ratio ?? -999))
  }, [plateau?.variants])

  const visibleVariants = showAll ? sortedVariants : sortedVariants.slice(0, 6)
  const isExempt = plateau?.status === 'not_applicable'
  const passed = plateau?.status === 'pass' || isExempt
  const minRet = plateau?.min_retention_ratio

  return (
    <article
      aria-label="参数高原留存率图"
      className="tb-plate flex flex-col gap-3 rounded-xl p-4 text-xs"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-table font-semibold text-primary">±20% 参数高原留存</h3>
        </div>
        {!plateau ? (
          <StatusBadge tone="neutral">待运行</StatusBadge>
        ) : isExempt ? (
          <StatusBadge tone="pos">无连续参数 · 豁免</StatusBadge>
        ) : (
          <StatusBadge tone={passed ? 'pos' : 'neg'}>
            最低留存 {minRet != null ? `${(minRet * 100).toFixed(0)}%` : passed ? '达标' : '未达标'}
          </StatusBadge>
        )}
      </header>

      {!plateau || isExempt || sortedVariants.length === 0 ? (
        <div className="flex h-[204px] items-center justify-center rounded-lg border border-dashed border-border bg-canvas/60 px-4 text-center text-xs text-muted">
          {isExempt ? '当前策略无连续数值参数，自动豁免 ±20% 参数扰动检验' : '尚未生成 ±20% 参数邻域扰动数据'}
        </div>
      ) : (
        <div className="rounded-lg border border-border bg-canvas/85 p-2.5">
          <ResponsiveSvgChart
            height={Math.max(180, visibleVariants.length * 30 + 38)}
            defaultWidth={540}
            ariaLabel="±20% 参数高原横向留存率柱状图"
            tooltip={tip}
          >
            {({ width, height }) => {
              const padL = 132
              const padR = 54
              const padT = 22
              const padB = 20
              const plotW = Math.max(100, width - padL - padR)
              const plotH = Math.max(60, height - padT - padB)
              const maxPct = Math.max(
                115,
                ...visibleVariants.map((v) => (isFiniteNum(v.retention_ratio) ? Math.min(160, Math.max(0, v.retention_ratio * 100)) : 0)),
              )
              const toX = (pct: number) => padL + (Math.max(0, Math.min(maxPct, pct)) / maxPct) * plotW
              const passX = toX(50)
              const baseX = toX(100)
              const rowH = plotH / Math.max(1, visibleVariants.length)
              const barH = Math.min(18, Math.max(10, rowH - 10))

              return (
                <>
                  <WarRoomSvgDefs prefix={uid} />
                  {[0, 50, 100].map((pct) => (
                    <g key={pct} data-plateau-threshold={pct === 50 ? '50' : undefined}>
                      <line
                        x1={toX(pct)}
                        x2={toX(pct)}
                        y1={padT}
                        y2={padT + plotH}
                        stroke={pct === 50 ? CHART_COLORS.pos : pct === 100 ? CHART_COLORS.gridStrong : CHART_COLORS.gridHorz}
                        strokeDasharray={pct === 50 ? '4 3' : pct === 100 ? '2 2' : undefined}
                        strokeWidth={pct === 50 ? 1.8 : 1}
                        filter={pct === 50 ? `url(#${uid}-glow-emerald)` : undefined}
                      />
                      <text
                        x={toX(pct)}
                        y={padT - 6}
                        textAnchor="middle"
                        fontSize="12"
                        fontFamily="ui-monospace, monospace"
                        fontWeight={pct === 50 ? '600' : '400'}
                        fill={pct === 50 ? CHART_COLORS.pos : CHART_COLORS.axisText}
                      >
                        {pct === 50 ? '≥50% 门槛' : `${pct}%`}
                      </text>
                    </g>
                  ))}

                  {visibleVariants.map((v, idx) => {
                    const cy = padT + idx * rowH + rowH / 2
                    const pct = isFiniteNum(v.retention_ratio) ? v.retention_ratio * 100 : 0
                    const clampedPct = Math.max(0, Math.min(maxPct, pct))
                    const barColor = v.passed ? CHART_COLORS.pos : CHART_COLORS.neg
                    const label = `${shortParamLabel(v.param_path)} ${fmtCompactParamVal(v.base_value)}→${fmtCompactParamVal(v.perturbed_value)}`
                    return (
                      <g
                        key={`${v.param_path}-${v.direction}-${idx}`}
                        data-plateau-row={v.param_path}
                        onMouseEnter={() =>
                          setTip({
                            x: Math.max(passX, toX(clampedPct)),
                            y: cy,
                            content: (
                              <div className="space-y-0.5">
                                <div className="font-mono font-semibold">{v.param_path}</div>
                                <div className="font-mono text-secondary">
                                  基准 {fmtCompactParamVal(v.base_value)} → 扰动 {fmtCompactParamVal(v.perturbed_value)}
                                </div>
                                <div className="font-mono">
                                  留存率 {isFiniteNum(v.retention_ratio) ? `${(v.retention_ratio * 100).toFixed(1)}%` : '—'} ·{' '}
                                  {v.passed ? '通过' : '未通过'}
                                </div>
                              </div>
                            ),
                          })
                        }
                        onMouseLeave={() => setTip(null)}
                      >
                        <text
                          x={padL - 8}
                          y={cy + 4}
                          textAnchor="end"
                          fontSize="12"
                          fontFamily="ui-monospace, monospace"
                          fill={CHART_COLORS.labelText}
                        >
                          {label.length > 18 ? `${label.slice(0, 17)}…` : label}
                        </text>
                        <rect
                          x={padL}
                          y={cy - barH / 2}
                          width={plotW}
                          height={barH}
                          rx={3}
                          fill="rgba(148, 163, 184, 0.08)"
                        />
                        <rect
                          x={padL}
                          y={cy - barH / 2}
                          width={Math.max(3, toX(clampedPct) - padL)}
                          height={barH}
                          rx={3}
                          fill={barColor}
                          fillOpacity={0.86}
                        />
                        <text
                          x={width - padR + 8}
                          y={cy + 4}
                          textAnchor="start"
                          fontSize="12"
                          fontWeight="600"
                          fontFamily="ui-monospace, monospace"
                          fill={barColor}
                        >
                          {isFiniteNum(v.retention_ratio) ? `${(v.retention_ratio * 100).toFixed(0)}%` : '—'}
                        </text>
                      </g>
                    )
                  })}
                  {/* Emphasize 50% threshold & 100% baseline dots */}
                  <line x1={passX} x2={passX} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.pos} strokeDasharray="4 3" strokeWidth="1.5" pointerEvents="none" />
                  <line x1={baseX} x2={baseX} y1={padT} y2={padT + plotH} stroke={CHART_COLORS.gridStrong} strokeDasharray="2 2" strokeWidth="1" pointerEvents="none" />
                </>
              )
            }}
          </ResponsiveSvgChart>
          {sortedVariants.length > 6 && (
            <div className="mt-1.5 flex justify-end">
              <button
                type="button"
                onClick={() => setShowAll((v) => !v)}
                className="text-xs font-medium text-info hover:underline"
              >
                {showAll ? '收起至前 6 项' : `展开全部 ${sortedVariants.length} 组扰动`}
              </button>
            </div>
          )}
        </div>
      )}
    </article>
  )
}

function MiniVolRegimeHeatmapCard({
  strategyId,
  onOpenStressTab,
}: {
  strategyId: number
  onOpenStressTab?: () => void
}) {
  const [metric, setMetric] = useState<MiniRegimeMetric>('ann_active_pp')
  const query = useQuery({
    ...regimeMatrixQuery({ strategyId, includeCrossAsset: false }),
    enabled: strategyId > 0,
  })
  const stability = query.data?.stability ?? null
  const regimeMap = useMemo(() => getRegimeMap(stability), [stability])

  return (
    <article
      aria-label="四态因果波动分期热力卡"
      className="tb-plate flex flex-col justify-between gap-3 rounded-xl p-4 text-xs"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Grid3X3 className="h-4 w-4 text-info" aria-hidden="true" />
          <h3 className="text-table font-semibold text-primary">4 态因果波动分期</h3>
          {stability?.regime_concentration_flag && <StatusBadge tone="warn">单一分期依赖</StatusBadge>}
        </div>
        <Segmented ariaLabel="四态波动指标切换" value={metric} options={MINI_REGIME_OPTIONS} onChange={setMetric} size="xs" />
      </header>

      {query.isPending ? (
        <div className="grid grid-cols-2 gap-2.5">
          {VOL_REGIME_ORDER.map((k) => (
            <div key={k} className="h-[96px] animate-pulse rounded-lg bg-elevated" />
          ))}
        </div>
      ) : !stability ? (
        <div className="flex h-[204px] items-center justify-center rounded-lg border border-dashed border-border bg-canvas/60 text-xs text-muted">
          暂无 4 态因果波动分期数据
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-2.5 tabular-nums">
          {VOL_REGIME_ORDER.map((regKey) => {
            const meta = VOL_REGIME_META[regKey]
            const row = regimeMap[regKey]
            const rawVal = row && !row.low_sample ? row[metric] : null
            const isNa = !row || row.low_sample || !isFiniteNum(rawVal)
            const cellStyle = isNa
              ? DARK_HATCHED_NA_STYLE
              : metric === 'hac_sharpe'
                ? darkDivergingCellStyle(rawVal, 1.5)
                : darkDivergingCellStyle(rawVal, 10)
            const heroVal = isNa
              ? 'N/A'
              : metric === 'ann_active_pp'
                ? fmtFinitePp(rawVal, 1, true)
                : metric === 'hac_sharpe'
                  ? fmtFiniteFixed(rawVal, 2, true)
                  : fmtFinitePct(rawVal, 1, true)
            return (
              <div
                key={regKey}
                data-mini-regime={regKey}
                data-low-sample={row?.low_sample ? 'true' : 'false'}
                style={cellStyle}
                className={cn(
                  'flex flex-col justify-between gap-1.5 rounded-lg border p-3',
                  isNa ? 'border-dashed border-border-strong text-muted' : 'border-white/10',
                )}
              >
                <div className="flex items-center justify-between gap-1">
                  <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                    <span aria-hidden="true" className={cn('h-2 w-2 rounded-full', meta.dot)} />
                    <span>{meta.shortLabel}</span>
                    <span className="font-mono text-xs opacity-75">{meta.rangeLabel}</span>
                  </span>
                  {row?.low_sample && (
                    <span className="rounded border border-border bg-canvas/85 px-1.5 py-0 text-xs text-secondary">
                      低样本
                    </span>
                  )}
                </div>
                <div className="font-mono text-lg font-semibold tracking-tight">{heroVal}</div>
                <div className="flex items-center justify-between gap-2 rounded bg-canvas/75 px-2 py-1 font-mono text-xs text-secondary">
                  <span>{row ? `${row.n_sessions}日` : '—'}</span>
                  <span>
                    {row?.low_sample
                      ? '样本不足'
                      : `夏普 ${fmtFiniteFixed(row?.hac_sharpe, 2, true)} · ES95 ${fmtEs95Loss(row?.hist_es_95_pct, 1)}`}
                  </span>
                </div>
              </div>
            )
          })}
        </div>
      )}

      <footer className="flex items-center justify-between text-xs text-muted tabular-nums">
        <span>
          {stability ? `覆盖 ${stability.covered_regimes}/4 态 · 正超额 ${stability.positive_regimes_count}/4` : '严格 ≤t-1 因果分位分层'}
        </span>
        {onOpenStressTab && (
          <button
            type="button"
            onClick={onOpenStressTab}
            className="inline-flex items-center gap-1 font-medium text-info hover:underline"
          >
            <span>压力与跨资产矩阵</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        )}
      </footer>
    </article>
  )
}
