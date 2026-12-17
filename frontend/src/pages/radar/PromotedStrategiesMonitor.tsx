import { useQueries } from '@tanstack/react-query'
import { ArrowRight, FlaskConical, Lock, Radio, ShieldAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import {
  type StrategyRecordModel,
  strategySignalQuery,
  strategyTearsheetQuery,
  type TargetExposureSignalResponse,
} from '@/api/queries'
import { CATEGORICAL_8 } from '@/components/charts/chartTheme'
import { ExposureArcGauge } from '@/components/charts/ExposureArcGauge'
import { Section, Segmented, type SegmentedOption, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { isNum } from '@/pages/market/marketFormat'
import { normalizeAllocationWeights, type RadarTopDevWatchItem } from './radarContracts'
import { type RecentSignalTrace, SignalPulseChart } from './SignalPulseChart'

type ExposureLaneMode = 'promoted' | 'top_dev'

function clampPct(v: number): number {
  return Math.max(0, Math.min(100, v * 100))
}

function fmtFracPct(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

/**
 * Layer 2 Left of the v7.0 `/radar` 3-Layer Battle Desk:
 * - Top aggregate `<ExposureArcGauge />` + merged ETF target-weight bar (`combined_symbol_weights` + `cash_weight`)
 * - Toggle between `实盘已晋升 (N)` and `Top Dev 观察中 (K)` (auto-selected when `N === 0` & `K > 0`)
 * - Strictly ZERO fake hardcoded `{26, 64, 94}` 4-pillar progress bars and ZERO OOS curves on Dev watchlist items.
 */
export function PortfolioExposureAndPulse({
  promotedStrategies,
  candidateCount = 0,
  signalsById,
  recentSignalTraces,
  combinedExposurePct,
  exposureDeltaPp,
  combinedSymbolWeights,
  cashWeight,
  topDevWatchlist = [],
  isPending,
  isError,
  errorMessage,
  chainValid,
  chainErrors,
  onInspectStrategy,
  onInspectStrategyById,
  onOpenStrategiesLab,
}: {
  promotedStrategies: StrategyRecordModel[]
  candidateCount?: number
  signalsById?: Record<number, TargetExposureSignalResponse>
  recentSignalTraces?: Record<number, RecentSignalTrace>
  combinedExposurePct?: number | null
  exposureDeltaPp?: number | null
  combinedSymbolWeights?: Record<string, number> | null
  cashWeight?: number | null
  topDevWatchlist?: readonly RadarTopDevWatchItem[]
  isPending: boolean
  isError: boolean
  errorMessage?: string
  chainValid?: boolean
  chainErrors?: string[]
  onInspectStrategy: (key: string, version: number) => void
  onInspectStrategyById?: (strategyId: number) => void
  onOpenStrategiesLab: () => void
}) {
  const { openQuickFact } = useQuickFact()
  const [userLaneChoice, setUserLaneChoice] = useState<ExposureLaneMode | null>(null)

  const promotedCount = promotedStrategies.length
  const devCount = topDevWatchlist.length
  const defaultLane: ExposureLaneMode = promotedCount === 0 && devCount > 0 ? 'top_dev' : 'promoted'
  const activeLane: ExposureLaneMode =
    userLaneChoice === 'top_dev' && devCount === 0 ? 'promoted' : (userLaneChoice ?? defaultLane)

  const signalQueries = useQueries({
    queries: promotedStrategies.map((s) => ({
      ...strategySignalQuery(s.id),
      enabled: s.id > 0 && !signalsById?.[s.id],
    })),
  })

  const tearsheetQueries = useQueries({
    queries: promotedStrategies.map((s) => ({
      ...strategyTearsheetQuery(s.id, 'full_unsealed', 'daily'),
      enabled: s.id > 0 && !recentSignalTraces?.[s.id],
    })),
  })

  // Derive aggregate live exposure + ETF weights (preferring backend v7.0 BFF fields, falling back to equal-weight live signals).
  const aggregate = useMemo(() => {
    const backendHasExp = isNum(combinedExposurePct)
    const { entries: bffEntries, cashWeight: bffCash } = normalizeAllocationWeights(combinedSymbolWeights, cashWeight)

    if (backendHasExp || bffEntries.length > 0) {
      const expFrac = backendHasExp ? Math.max(0, Math.min(1, combinedExposurePct / 100)) : null
      const prevFrac =
        expFrac != null && isNum(exposureDeltaPp)
          ? Math.max(0, Math.min(1, (combinedExposurePct! - exposureDeltaPp) / 100))
          : null
      const resolvedCash =
        bffCash != null ? bffCash : expFrac != null ? Math.max(0, 1 - expFrac) : null
      return {
        exposureFrac: expFrac,
        prevExposureFrac: prevFrac,
        symbolEntries: bffEntries,
        cashFrac: resolvedCash,
        hasLiveAggregate: expFrac != null || bffEntries.length > 0,
      }
    }

    const loadedSignals = promotedStrategies
      .map((s, idx) => signalsById?.[s.id] ?? signalQueries[idx]?.data)
      .filter((sig): sig is TargetExposureSignalResponse => Boolean(sig && sig.complete && isNum(sig.sleeve_exposure)))
    if (loadedSignals.length === 0) {
      return {
        exposureFrac: null,
        prevExposureFrac: null,
        symbolEntries: [] as Array<{ symbol: string; weight: number }>,
        cashFrac: null,
        hasLiveAggregate: false,
      }
    }

    const n = loadedSignals.length
    const avgExp = loadedSignals.reduce((acc, s) => acc + (s.sleeve_exposure ?? 0), 0) / n
    const prevVals = loadedSignals
      .map((s) => s.prev_sleeve_exposure)
      .filter((v): v is number => isNum(v))
    const avgPrev = prevVals.length === n ? prevVals.reduce((a, b) => a + b, 0) / n : null
    const mergedMap = new Map<string, number>()
    for (const sig of loadedSignals) {
      for (const leg of sig.legs) {
        if (leg.weight > 0) {
          const sym = leg.symbol.trim().toUpperCase()
          mergedMap.set(sym, (mergedMap.get(sym) ?? 0) + leg.weight / n)
        }
      }
    }
    const symbolEntries = Array.from(mergedMap.entries())
      .map(([symbol, weight]) => ({ symbol, weight }))
      .sort((a, b) => b.weight - a.weight || a.symbol.localeCompare(b.symbol))
    return {
      exposureFrac: Math.max(0, Math.min(1, avgExp)),
      prevExposureFrac: avgPrev != null ? Math.max(0, Math.min(1, avgPrev)) : null,
      symbolEntries,
      cashFrac: Math.max(0, 1 - avgExp),
      hasLiveAggregate: true,
    }
  }, [cashWeight, combinedExposurePct, combinedSymbolWeights, exposureDeltaPp, promotedStrategies, signalQueries, signalsById])

  const laneOptions: readonly SegmentedOption<ExposureLaneMode>[] = [
    { value: 'promoted', label: `实盘已晋升 (${promotedCount})` },
    { value: 'top_dev', label: `Top Dev 观察中 (${devCount})` },
  ]

  return (
    <Section
      ariaLabel="已晋升策略实时暴露监控"
      title={
        <span className="inline-flex items-center gap-2">
          <Radio className="h-4 w-4 text-info" aria-hidden="true" />
          <span>组合目标敞口与策略脉冲</span>
        </span>
      }
      subtitle={`已晋升生效 ${promotedCount} 项 · 样本内观察 ${devCount} 项`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            ariaLabel="策略暴露视角切换"
            size="xs"
            value={activeLane}
            options={laneOptions}
            onChange={setUserLaneChoice}
          />
          <button
            type="button"
            onClick={onOpenStrategiesLab}
            className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-medium text-info hover:underline"
          >
            <span>策略流水线</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      }
      divided={false}
    >
      {chainValid === false && (
        <div
          role="alert"
          className="flex flex-col gap-1 rounded-lg border border-rose-500/30 bg-rose-500/12 px-3.5 py-2.5 text-xs text-neg"
        >
          <div className="flex items-center gap-1.5 font-semibold">
            <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>策略审计链校验异常，信号可信度已受限</span>
          </div>
          {chainErrors && chainErrors.length > 0 && (
            <ul className="list-disc pl-4">
              {chainErrors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Top Aggregate Exposure Arc Gauge + Merged ETF Target-Weight Ribbon */}
      {!isPending && !isError && (aggregate.hasLiveAggregate || promotedCount > 0) && (
        <div
          aria-label="实盘组合汇总敞口"
          className="tb-glass grid grid-cols-1 items-center gap-3.5 rounded-xl p-3.5 sm:grid-cols-[164px_minmax(0,1fr)]"
        >
          <div className="flex justify-center">
            <ExposureArcGauge
              exposure={aggregate.exposureFrac}
              prevExposure={aggregate.prevExposureFrac}
              complete={aggregate.exposureFrac != null}
              label="实盘合并敞口"
              width={160}
              ariaLabel="实盘组合汇总目标敞口"
            />
          </div>
          <div className="flex min-w-0 flex-col gap-2.5 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-table font-semibold text-primary">实盘合并 ETF 目标权重</span>
              <StatusBadge tone={aggregate.exposureFrac != null ? 'pos' : 'neutral'}>
                {aggregate.exposureFrac != null
                  ? `合并敞口 ${(aggregate.exposureFrac * 100).toFixed(1)}%`
                  : '待完整信号'}
              </StatusBadge>
            </div>

            <div
              aria-label="合并目标权重条"
              className="flex h-3 w-full overflow-hidden rounded-full border border-border bg-surface"
            >
              {aggregate.symbolEntries.map((item, idx) => (
                <div
                  key={item.symbol}
                  title={`${item.symbol} ${fmtFracPct(item.weight, 1)}`}
                  style={{
                    width: `${clampPct(item.weight)}%`,
                    backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length],
                  }}
                  className="h-full transition-all"
                />
              ))}
              {aggregate.cashFrac != null && aggregate.cashFrac > 0.001 && (
                <div
                  title={`现金 ${fmtFracPct(aggregate.cashFrac, 1)}`}
                  style={{ width: `${clampPct(aggregate.cashFrac)}%` }}
                  className="h-full bg-slate-700/60"
                />
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 tabular-nums">
              {aggregate.symbolEntries.map((item, idx) => (
                <button
                  key={item.symbol}
                  type="button"
                  onClick={() => openQuickFact(item.symbol)}
                  className="inline-flex items-center gap-1.5 text-secondary hover:text-primary"
                >
                  <span
                    aria-hidden="true"
                    className="h-2 w-2 rounded-full"
                    style={{ backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length] }}
                  />
                  <span className="font-mono font-semibold text-primary">{item.symbol}</span>
                  <span className="font-mono">{fmtFracPct(item.weight, 0)}</span>
                </button>
              ))}
              {aggregate.cashFrac != null && (
                <span className="inline-flex items-center gap-1.5 text-muted">
                  <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-600" />
                  <span className="font-mono">现金 {fmtFracPct(aggregate.cashFrac, 0)}</span>
                </span>
              )}
            </div>
          </div>
        </div>
      )}

      {isError ? (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-3.5 py-3 text-table text-neg"
        >
          策略实时信号读取失败：{errorMessage ?? '请检查本地服务'}
        </div>
      ) : isPending ? (
        <div role="status" aria-busy="true" className="tb-glass h-56 animate-pulse rounded-xl p-4" />
      ) : activeLane === 'top_dev' ? (
        <TopDevWatchlistPanel
          items={topDevWatchlist}
          onInspectById={(id) => onInspectStrategyById?.(id)}
          onOpenStrategiesLab={onOpenStrategiesLab}
        />
      ) : promotedStrategies.length === 0 ? (
        <div
          aria-label="实盘策略空态提示"
          className="tb-glass flex flex-col gap-3 rounded-xl p-5 text-table"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Lock className="h-4 w-4 text-info" aria-hidden="true" />
              <span className="font-semibold text-primary">暂无已晋升实盘策略</span>
            </div>
            <StatusBadge tone="neutral">
              已晋升 0 · 研究队列 {candidateCount}
            </StatusBadge>
          </div>
          <p className="text-xs leading-relaxed text-secondary">
            仅通过全部样本内门控、压力测试与人工样本外验收的策略会进入实盘敞口监控；严禁将未晋升样本内模型伪装为实盘仓位。
          </p>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3 text-xs">
            {devCount > 0 ? (
              <button
                type="button"
                onClick={() => setUserLaneChoice('top_dev')}
                className="inline-flex items-center gap-1.5 font-medium text-warn hover:underline"
              >
                <FlaskConical className="h-3.5 w-3.5" aria-hidden="true" />
                <span>查看 Top Dev 观察名单 ({devCount})</span>
              </button>
            ) : (
              <span className="text-muted">可通过 CLI 运行探索与门控筛选</span>
            )}
            <Link
              to="/quant?tab=strategies"
              className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
            >
              <span>进入策略流水线</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {promotedStrategies.map((strategy, idx) => {
            const sigQ = signalQueries[idx]
            const tsQ = tearsheetQueries[idx]
            const bffSignal = signalsById?.[strategy.id]
            const bffTrace = recentSignalTraces?.[strategy.id] ?? null
            return (
              <SignalPulseChart
                key={`${strategy.key}-v${strategy.version}`}
                strategy={strategy}
                signal={bffSignal ?? sigQ?.data}
                signalPending={!bffSignal && Boolean(sigQ?.isPending)}
                signalError={
                  !bffSignal && sigQ?.isError ? (sigQ.error instanceof Error ? sigQ.error.message : '未知错误') : null
                }
                tearsheet={bffTrace ? null : (tsQ?.data ?? null)}
                tearsheetPending={!bffTrace && Boolean(tsQ?.isPending)}
                recentSignalTrace={bffTrace}
                onInspectStrategy={onInspectStrategy}
              />
            )
          })}
        </div>
      )}
    </Section>
  )
}

function TopDevWatchlistPanel({
  items,
  onInspectById,
  onOpenStrategiesLab,
}: {
  items: readonly RadarTopDevWatchItem[]
  onInspectById: (strategyId: number) => void
  onOpenStrategiesLab: () => void
}) {
  const { openQuickFact } = useQuickFact()

  return (
    <div
      aria-label="Top Dev 观察名单"
      className="tb-glass flex flex-col gap-3 rounded-xl border-amber-500/30 p-4 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/35 bg-amber-500/12 px-3 py-2 text-warn">
        <div className="flex items-center gap-2 font-semibold">
          <FlaskConical className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>样本内试运行 · 未过OOS · 非实盘</span>
        </div>
        <StatusBadge tone="warn">严守零 OOS 曲线泄露</StatusBadge>
      </div>

      {items.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border bg-canvas/60 px-4 py-6 text-center text-secondary">
          暂无可观察的 Top Dev 候选策略
        </div>
      ) : (
        <div className="flex flex-col gap-2.5">
          {items.map((item) => {
            const devExp = isNum(item.dev_exposure_pct) ? Math.max(0, Math.min(100, item.dev_exposure_pct)) : null
            return (
              <article
                key={item.strategy_id}
                aria-label={`Dev 观察策略 ${item.key}`}
                className="flex flex-col gap-2 rounded-lg border border-border bg-canvas/85 p-3 transition-colors hover:border-border-strong"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="truncate text-table font-semibold text-primary">{item.name}</span>
                    <span className="font-mono text-muted">
                      {item.key} v{item.version}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <StatusBadge tone={item.promote_eligible ? 'info' : 'neutral'}>
                      {item.promote_eligible ? '待人工解封 OOS' : item.block_badge || '样本内研究'}
                    </StatusBadge>
                    {item.oos_sealed && (
                      <StatusBadge tone="stale">
                        <Lock className="h-3 w-3" aria-hidden="true" />
                        <span>OOS 封存</span>
                      </StatusBadge>
                    )}
                  </div>
                </div>

                {/* Single-point Dev exposure bar + Sharpe + Primary Symbol (ZERO OOS curves!) */}
                <div className="grid grid-cols-3 gap-2 tabular-nums">
                  <div className="rounded border border-border bg-surface/80 px-2.5 py-1.5">
                    <div className="text-muted">Dev 末日暴露</div>
                    <div className="mt-0.5 font-mono text-table font-semibold text-primary">
                      {devExp != null ? `${devExp.toFixed(1)}%` : '—'}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/80 px-2.5 py-1.5">
                    <div className="text-muted">Dev 夏普</div>
                    <div className="mt-0.5 font-mono text-table font-semibold text-primary">
                      {isNum(item.dev_sharpe) ? item.dev_sharpe.toFixed(2) : '—'}
                    </div>
                  </div>
                  <div className="rounded border border-border bg-surface/80 px-2.5 py-1.5">
                    <div className="text-muted">主标的</div>
                    <div className="mt-0.5 font-mono text-table font-semibold">
                      {item.primary_symbol ? (
                        <button
                          type="button"
                          onClick={() => openQuickFact(item.primary_symbol!)}
                          className="text-info hover:underline"
                        >
                          {item.primary_symbol}
                        </button>
                      ) : (
                        <span className="text-muted">—</span>
                      )}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 text-muted tabular-nums">
                  <span className="font-mono">
                    样本内截断 {item.dev_cutoff_date ?? '—'} · 族 {item.hypothesis_family ?? '—'}
                  </span>
                  <button
                    type="button"
                    onClick={() => onInspectById(item.strategy_id)}
                    className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                  >
                    <span>在策略流水线检视</span>
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      )}

      <div className="flex items-center justify-between border-t border-border pt-2.5 text-secondary">
        <span>仅展示样本内单点状态，禁止绘制未解封 OOS 曲线</span>
        <button
          type="button"
          onClick={onOpenStrategiesLab}
          className="inline-flex items-center gap-1 font-medium text-info hover:underline"
        >
          <span>全部策略</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  )
}

export const PromotedStrategiesMonitor = PortfolioExposureAndPulse
