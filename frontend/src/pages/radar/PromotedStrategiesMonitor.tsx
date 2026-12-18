import { useQueries } from '@tanstack/react-query'
import { ArrowRight, ChevronDown, ChevronUp, FlaskConical, Lock, Pin, Radio, ShieldAlert } from 'lucide-react'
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
import {
  normalizeAllocationWeights,
  type PinnedCombinerPresetModel,
  type RadarTopDevWatchItem,
} from './radarContracts'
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
 * Layer 2 Left of the v8.0 `/radar` Battle Desk:
 * - When `promotedStrategies.length === 0`, collapses cleanly into a sleek 1-line Obsidian R&D Pipeline Status Bar
 *   (`实盘策略 0 · 待揭封 OOS X · 研究中 Y → 进入量化验证`) instead of wasting 50% of the viewport on a 2022-11-30 Dev card!
 * - When `promotedStrategies.length > 0`, displays aggregate `<ExposureArcGauge />`, merged ETF target-weight bar,
 *   optional pinned combiner preset badge, and live `<SignalPulseChart />` lanes.
 */
export function PortfolioExposureAndPulse({
  promotedStrategies,
  candidateCount = 0,
  unreviewedDevReadyCount = 0,
  pinnedCombinerPreset = null,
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
  unreviewedDevReadyCount?: number
  pinnedCombinerPreset?: PinnedCombinerPresetModel | null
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
  const [userLaneChoice, setUserLaneChoice] = useState<ExposureLaneMode>('promoted')
  const [devDrawerOpen, setDevDrawerOpen] = useState(false)

  const promotedCount = promotedStrategies.length
  const devCount = topDevWatchlist.length
  const activeLane: ExposureLaneMode = userLaneChoice === 'top_dev' && devCount === 0 ? 'promoted' : userLaneChoice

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

  // Compact 1-Line R&D Pipeline Status Bar when 0 promoted strategies exist (v8.0 viewport reclamation!)
  if (!isPending && !isError && promotedCount === 0) {
    return (
      <section aria-label="已晋升策略实时暴露监控" className="flex flex-col gap-3">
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

        <div
          aria-label="实盘策略空态提示"
          data-testid="zero-promoted-pipeline-bar"
          className="tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-2.5">
            <Lock className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
            <span className="font-semibold text-primary">
              实盘策略 <span className="font-mono">0</span>
            </span>
            <span className="text-muted">·</span>
            <span className="text-secondary">
              待揭封 OOS <strong className="font-mono text-info">{unreviewedDevReadyCount}</strong>
            </span>
            <span className="text-muted">·</span>
            <span className="text-secondary">
              研究中 <strong className="font-mono text-primary">{candidateCount}</strong>
            </span>
            {pinnedCombinerPreset && (
              <StatusBadge tone="violet">
                <Pin className="h-3 w-3" aria-hidden="true" />
                <span>
                  已钉选组合（{pinnedCombinerPreset.strategy_ids?.length ?? 0} 策略 · {pinnedCombinerPreset.weighting}）
                </span>
              </StatusBadge>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {devCount > 0 && (
              <button
                type="button"
                aria-expanded={devDrawerOpen}
                onClick={() => setDevDrawerOpen((v) => !v)}
                className="inline-flex items-center gap-1 rounded-md border border-border-strong bg-canvas px-2.5 py-1 text-xs text-secondary transition-colors hover:bg-hover hover:text-primary"
              >
                <FlaskConical className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                <span>{devDrawerOpen ? '收起 Dev 观察' : `展开 Dev 观察 (${devCount})`}</span>
                {devDrawerOpen ? (
                  <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                )}
              </button>
            )}
            <Link
              to="/quant?tab=strategies"
              className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
            >
              <span>进入量化验证</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>

        {/* Optional on-demand Dev preview + aggregate target bar ONLY when explicitly expanded */}
        {devDrawerOpen && devCount > 0 && (
          <div className="flex flex-col gap-3">
            {aggregate.hasLiveAggregate && (
              <AggregateExposureSummaryCard aggregate={aggregate} onOpenQuickFact={openQuickFact} />
            )}
            <TopDevWatchlistPanel
              items={topDevWatchlist}
              onInspectById={(id) => onInspectStrategyById?.(id)}
              onOpenStrategiesLab={onOpenStrategiesLab}
            />
          </div>
        )}
      </section>
    )
  }

  const laneOptions: readonly SegmentedOption<ExposureLaneMode>[] = [
    { value: 'promoted', label: `实盘已晋升 (${promotedCount})` },
    ...(devCount > 0 ? [{ value: 'top_dev' as const, label: `Top Dev 观察中 (${devCount})` }] : []),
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
          {pinnedCombinerPreset && (
            <StatusBadge tone="violet">
              <Pin className="h-3 w-3" aria-hidden="true" />
              <span>已钉选配方 ({pinnedCombinerPreset.weighting})</span>
            </StatusBadge>
          )}
          {laneOptions.length > 1 && (
            <Segmented
              ariaLabel="策略暴露视角切换"
              size="xs"
              value={activeLane}
              options={laneOptions}
              onChange={setUserLaneChoice}
            />
          )}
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

      {!isPending && !isError && (aggregate.hasLiveAggregate || promotedCount > 0) && (
        <AggregateExposureSummaryCard aggregate={aggregate} onOpenQuickFact={openQuickFact} />
      )}

      {isError ? (
        <div
          role="alert"
          className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-3.5 py-3 text-table text-neg"
        >
          策略实时信号读取失败：{errorMessage ?? '请检查本地服务'}
        </div>
      ) : isPending ? (
        <div role="status" aria-busy="true" className="tb-plate h-32 animate-pulse p-4" />
      ) : activeLane === 'top_dev' ? (
        <TopDevWatchlistPanel
          items={topDevWatchlist}
          onInspectById={(id) => onInspectStrategyById?.(id)}
          onOpenStrategiesLab={onOpenStrategiesLab}
        />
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

function AggregateExposureSummaryCard({
  aggregate,
  onOpenQuickFact,
}: {
  aggregate: {
    exposureFrac: number | null
    prevExposureFrac: number | null
    symbolEntries: Array<{ symbol: string; weight: number }>
    cashFrac: number | null
  }
  onOpenQuickFact: (symbol: string) => void
}) {
  return (
    <div
      aria-label="实盘组合汇总敞口"
      className="tb-plate grid grid-cols-1 items-center gap-3.5 p-4 sm:grid-cols-[164px_minmax(0,1fr)]"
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
          className="flex h-3 w-full overflow-hidden rounded-full border border-border bg-canvas"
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
              onClick={() => onOpenQuickFact(item.symbol)}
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
      className="tb-plate flex flex-col gap-3 border-amber-500/25 p-4 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border pb-2.5 text-warn">
        <div className="flex items-center gap-2 font-semibold">
          <FlaskConical className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>样本内试运行 · 未过OOS · 非实盘</span>
        </div>
        <StatusBadge tone="warn">严守零 OOS 曲线泄露</StatusBadge>
      </div>

      {items.length === 0 ? (
        <div className="px-4 py-4 text-center text-secondary">暂无可观察的 Top Dev 候选策略</div>
      ) : (
        <div className="divide-y divide-border">
          {items.map((item) => {
            const devExp = isNum(item.dev_exposure_pct) ? Math.max(0, Math.min(100, item.dev_exposure_pct)) : null
            return (
              <article
                key={item.strategy_id}
                aria-label={`Dev 观察策略 ${item.key}`}
                className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0"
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

                <div className="flex flex-wrap items-center justify-between gap-3 font-mono text-xs tabular-nums">
                  <div className="flex flex-wrap items-center gap-4 text-secondary">
                    <span>
                      Dev 末日暴露 <strong className="text-primary">{devExp != null ? `${devExp.toFixed(1)}%` : '—'}</strong>
                    </span>
                    <span>
                      Dev 夏普 <strong className="text-primary">{isNum(item.dev_sharpe) ? item.dev_sharpe.toFixed(2) : '—'}</strong>
                    </span>
                    <span>
                      主标的{' '}
                      {item.primary_symbol ? (
                        <button
                          type="button"
                          onClick={() => openQuickFact(item.primary_symbol!)}
                          className="font-semibold text-info hover:underline"
                        >
                          {item.primary_symbol}
                        </button>
                      ) : (
                        <span className="text-muted">—</span>
                      )}
                    </span>
                    <span className="text-muted">截断 {item.dev_cutoff_date ?? '—'}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => onInspectById(item.strategy_id)}
                    className="inline-flex items-center gap-1 font-sans font-medium text-info hover:underline"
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
