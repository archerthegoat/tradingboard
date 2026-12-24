import { useQueries } from '@tanstack/react-query'
import { ArrowRight, Lock, Pin, Radio, ShieldAlert } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import {
  type StrategyRecordModel,
  strategySignalQuery,
  type TargetExposureSignalResponse,
} from '@/api/queries'
import { CATEGORICAL_8 } from '@/components/charts/chartTheme'
import { ExposureArcGauge } from '@/components/charts/ExposureArcGauge'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { isNum } from '@/pages/market/marketFormat'
import {
  normalizeAllocationWeights,
  type PinnedCombinerPresetModel,
} from './radarContracts'
import type { RecentSignalTrace } from './SignalPulseChart'

function clampPct(v: number): number {
  return Math.max(0, Math.min(100, v * 100))
}

function fmtFracPct(v: number | null | undefined, digits = 0): string {
  if (!isNum(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}

/**
 * L0 Combined Exposure Bar for Tab 1 (`/radar`):
 * - Surfaces aggregate `<ExposureArcGauge />` + merged ETF target-weight bar ONLY.
 * - Per-strategy `<SignalPulseChart />` lanes live on `/quant?tab=strategies` to keep `/radar` focused.
 */
export function PortfolioExposureAndPulse({
  promotedStrategies,
  candidateCount = 0,
  unreviewedDevReadyCount = 0,
  pinnedCombinerPreset = null,
  signalsById,
  combinedExposurePct,
  exposureDeltaPp,
  combinedSymbolWeights,
  cashWeight,
  isPending,
  isError,
  errorMessage,
  chainValid,
  chainErrors,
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
  isPending: boolean
  isError: boolean
  errorMessage?: string
  chainValid?: boolean
  chainErrors?: string[]
  onInspectStrategy?: (key: string, version: number) => void
  onOpenStrategiesLab?: () => void
}) {
  const { openQuickFact } = useQuickFact()
  const promotedCount = promotedStrategies.length

  const signalQueries = useQueries({
    queries: promotedStrategies.map((s) => ({
      ...strategySignalQuery(s.id),
      enabled: s.id > 0 && !signalsById?.[s.id],
    })),
  })

  const aggregate = useMemo(() => {
    const backendHasExp = isNum(combinedExposurePct)
    const { entries: bffEntries, cashWeight: bffCash } = normalizeAllocationWeights(combinedSymbolWeights, cashWeight)

    const loadedAll = promotedStrategies.map((s, idx) => {
      const bffSig = signalsById?.[s.id]
      const q = signalQueries[idx]
      return {
        strategy: s,
        signal: bffSig ?? q?.data ?? null,
        isError: !bffSig && Boolean(q?.isError),
        errorMessage: !bffSig && q?.error instanceof Error ? q.error.message : null,
      }
    })
    const incompleteEntries = loadedAll.filter((entry) => entry.signal != null && !entry.signal.complete)
    const errorEntries = loadedAll.filter((entry) => entry.signal == null && entry.isError)
    const loadedSignals = loadedAll
      .map((entry) => entry.signal)
      .filter((sig): sig is TargetExposureSignalResponse => Boolean(sig && sig.complete && isNum(sig.sleeve_exposure)))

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
        incompleteEntries,
        errorEntries,
      }
    }

    if (loadedSignals.length === 0) {
      return {
        exposureFrac: null,
        prevExposureFrac: null,
        symbolEntries: [] as Array<{ symbol: string; weight: number }>,
        cashFrac: null,
        hasLiveAggregate: false,
        incompleteEntries,
        errorEntries,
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
      incompleteEntries,
      errorEntries,
    }
  }, [cashWeight, combinedExposurePct, combinedSymbolWeights, exposureDeltaPp, promotedStrategies, signalQueries, signalsById])

  if (!isPending && !isError && promotedCount === 0) {
    return (
      <section aria-label="已晋升策略实时暴露监控" className="flex flex-col gap-2">
        {chainValid === false && (
          <div
            role="alert"
            className="flex flex-col gap-1 border-l-2 border-l-neg px-3.5 py-2 text-xs text-neg"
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
          className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3 text-xs tabular-nums"
        >
          <div className="flex flex-wrap items-center gap-2.5">
            <Lock className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
            <span className="font-medium text-primary">暂无已上线策略</span>
            {pinnedCombinerPreset && (
              <StatusBadge tone="info" className="text-xs">
                <Pin className="h-3 w-3" aria-hidden="true" />
                <span>已钉选配方 ({pinnedCombinerPreset.weighting})</span>
              </StatusBadge>
            )}
            {(unreviewedDevReadyCount > 0 || candidateCount > 0) && (
              <>
                <span className="text-muted">·</span>
                <span className="text-secondary">
                  待解封样本外 <strong className="font-mono text-info">{unreviewedDevReadyCount}</strong> · 研究中{' '}
                  <strong className="font-mono text-primary">{candidateCount}</strong>
                </span>
              </>
            )}
          </div>

          <Link
            to="/quant?tab=strategies"
            className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
          >
            <span>前往量化验证查看候选</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </section>
    )
  }

  return (
    <section
      aria-label="已晋升策略实时暴露监控"
      data-testid="promoted-exposure-bar"
      className="tb-plate flex flex-col gap-3 p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2.5">
          <Radio className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
          <h2 className="text-table font-semibold tracking-tight text-primary">
            已上线组合目标敞口
          </h2>
          <span className="font-mono text-muted">
            已上线生效 {promotedCount} 项
            {aggregate.incompleteEntries.length > 0
              ? ` · ${aggregate.incompleteEntries.length} 项数据未齐暂停`
              : ''}
          </span>
          {pinnedCombinerPreset && (
            <StatusBadge tone="info">
              <Pin className="h-3 w-3" aria-hidden="true" />
              <span>已钉选配方 ({pinnedCombinerPreset.weighting})</span>
            </StatusBadge>
          )}
        </div>

        <Link
          to="/quant?tab=strategies"
          data-testid="view-strategy-traces-link"
          className="inline-flex items-center gap-1 whitespace-nowrap font-medium text-info transition-colors hover:text-primary"
        >
          <span>查看策略信号轨迹</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      {chainValid === false && (
        <div
          role="alert"
          className="flex flex-col gap-1 border-l-2 border-l-neg px-3.5 py-2 text-xs text-neg"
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

      {isError ? (
        <div
          role="alert"
          className="border-l-2 border-l-neg px-3.5 py-2 text-table text-neg"
        >
          策略实时信号读取失败：{errorMessage ?? '请检查本地服务'}
        </div>
      ) : isPending ? (
        <div role="status" aria-busy="true" className="h-20 animate-pulse rounded bg-elevated" />
      ) : (
        <>
          <AggregateExposureSummaryRow aggregate={aggregate} onOpenQuickFact={openQuickFact} />
          {(aggregate.incompleteEntries.length > 0 || aggregate.errorEntries.length > 0) && (
            <div className="flex flex-col gap-1.5 border-t border-border pt-2.5">
              {aggregate.errorEntries.map(({ strategy, errorMessage: sigErr }) => (
                <div
                  key={`err-${strategy.id}`}
                  role="alert"
                  data-testid={`promoted-strategy-error-${strategy.key}`}
                  className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-l-neg pl-3 py-1 text-xs text-neg"
                >
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    <span className="font-mono font-semibold text-primary">{strategy.key}</span>
                    <span>实时信号读取失败（严禁沿用前值）</span>
                    {sigErr && <span className="text-secondary">· {sigErr}</span>}
                  </div>
                  <Link
                    to={`/quant?tab=strategies&skey=${encodeURIComponent(strategy.key)}&sv=${strategy.version}&stab=signal`}
                    className="shrink-0 whitespace-nowrap font-medium text-info hover:text-primary"
                  >
                    详情 →
                  </Link>
                </div>
              ))}
              {aggregate.incompleteEntries.map(({ strategy, signal }) => {
                const reasonText =
                  signal?.missing_reasons && signal.missing_reasons.length > 0
                    ? signal.missing_reasons.map((r) => r.label).join('、')
                    : '输入数据不完整'
                return (
                  <div
                    key={strategy.id}
                    role="alert"
                    data-testid={`promoted-strategy-paused-${strategy.key}`}
                    className="flex flex-wrap items-center justify-between gap-2 border-l-2 border-l-warn pl-3 py-1 text-xs text-warn"
                  >
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      <ShieldAlert className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span className="font-mono font-semibold text-primary">{strategy.key}</span>
                      <span>数据未齐 · 暂停输出目标仓位（严禁沿用前值）</span>
                      <span className="text-secondary">· {reasonText}</span>
                    </div>
                    <Link
                      to={`/quant?tab=strategies&skey=${encodeURIComponent(strategy.key)}&sv=${strategy.version}&stab=signal`}
                      className="shrink-0 whitespace-nowrap font-medium text-info hover:text-primary"
                    >
                      详情 →
                    </Link>
                  </div>
                )
              })}
            </div>
          )}
        </>
      )}
    </section>
  )
}

function AggregateExposureSummaryRow({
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
      className="tb-porcelain grid grid-cols-1 items-center gap-4 p-4 sm:grid-cols-[152px_minmax(0,1fr)]"
    >
      <div className="flex justify-center">
        <ExposureArcGauge
          exposure={aggregate.exposureFrac}
          prevExposure={aggregate.prevExposureFrac}
          complete={aggregate.exposureFrac != null}
          label="实盘合并敞口"
          width={148}
          ariaLabel="实盘组合汇总目标敞口"
        />
      </div>
      <div className="flex min-w-0 flex-col gap-2.5 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-table font-medium text-primary">合并目标权重</span>
          <span
            className={
              aggregate.exposureFrac != null
                ? 'font-mono font-semibold text-pos tabular-nums'
                : 'font-mono text-muted'
            }
          >
            {aggregate.exposureFrac != null
              ? `合并敞口 ${(aggregate.exposureFrac * 100).toFixed(1)}%`
              : '待完整信号'}
          </span>
        </div>

        <div
          aria-label="合并目标权重条"
          className="flex h-2.5 w-full overflow-hidden rounded-full bg-elevated ring-1 ring-border"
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
              className="h-full bg-slate-300"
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
              <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate-400" />
              <span className="font-mono">现金 {fmtFracPct(aggregate.cashFrac, 0)}</span>
            </span>
          )}
        </div>
      </div>
    </div>
  )
}

export const PromotedStrategiesMonitor = PortfolioExposureAndPulse
