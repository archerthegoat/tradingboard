import { useQueries } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, CheckCircle2, Lock, Radio, ShieldAlert, ShieldCheck } from 'lucide-react'
import { Link } from 'react-router'
import { type StrategyRecordModel, strategySignalQuery } from '@/api/queries'
import { cn } from '@/lib/utils'
import {
  fmtExposurePct,
  fmtFixed,
  readStrategyName,
  STRATEGY_OBJECTIVE_META,
} from '@/pages/events/strategyHelpers'

export function PromotedStrategiesMonitor({
  promotedStrategies,
  isPending,
  isError,
  errorMessage,
  chainValid,
  chainErrors,
  onInspectStrategy,
  onOpenStrategiesLab,
}: {
  promotedStrategies: StrategyRecordModel[]
  isPending: boolean
  isError: boolean
  errorMessage?: string
  chainValid?: boolean
  chainErrors?: string[]
  onInspectStrategy: (key: string, version: number) => void
  onOpenStrategiesLab: () => void
}) {
  const signalQueries = useQueries({
    queries: promotedStrategies.map((strategy) => ({
      ...strategySignalQuery(strategy.id),
      enabled: strategy.id > 0,
    })),
  })

  return (
    <section aria-label="已晋升策略实时暴露监控" className="flex flex-col gap-2.5 border-t pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
            <Radio className="h-3.5 w-3.5 text-sky-700" aria-hidden="true" />
            <span>已晋升策略实时暴露（target_exposure/1）</span>
          </span>
          <span className="text-muted-foreground tabular-nums">已晋升生效 {promotedStrategies.length} 项</span>
          <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-muted-foreground">
            PRAGMA query_only = ON · 归一化暴露 + 原始交易价参考止损
          </span>
        </div>
        {promotedStrategies.length > 0 && (
          <button
            type="button"
            onClick={onOpenStrategiesLab}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-800 hover:underline whitespace-nowrap"
          >
            <span>查看策略验证实验室</span>
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </button>
        )}
      </div>

      {chainValid === false && (
        <div
          role="alert"
          className="flex flex-col gap-1 rounded-md border border-red-300 bg-red-50/80 px-3 py-2 text-xs text-red-950"
        >
          <div className="flex items-center gap-1.5 font-semibold">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-red-700" aria-hidden="true" />
            <span>strategy_trials 哈希链校验异常，策略信号可信度已标记受限</span>
          </div>
          {chainErrors && chainErrors.length > 0 && (
            <ul className="list-disc pl-4 text-[11px]">
              {chainErrors.map((err) => (
                <li key={err}>{err}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {isError ? (
        <div role="alert" className="rounded-md border border-red-200 bg-red-50/70 px-3 py-2 text-xs text-red-900">
          策略实时信号列表读取失败：{errorMessage ?? '请检查本地服务'}
        </div>
      ) : isPending ? (
        <div
          role="status"
          aria-busy="true"
          className="flex items-center gap-2 rounded-md border border-dashed bg-neutral-50/70 px-3 py-2 text-xs text-muted-foreground"
        >
          <span>正在读取已晋升策略实时暴露…</span>
        </div>
      ) : promotedStrategies.length === 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed border-neutral-300 bg-neutral-50/70 px-3 py-2 text-xs text-muted-foreground">
          <div className="flex items-center gap-1.5">
            <Lock className="h-3.5 w-3.5 shrink-0 text-neutral-500" aria-hidden="true" />
            <span>当前暂无已晋升策略 · 全部策略处于 Dev 探索阶段，OOS 仍处于封存状态</span>
          </div>
          <Link
            to="/quant?tab=strategies"
            className="inline-flex shrink-0 items-center gap-1 font-medium text-sky-800 hover:underline whitespace-nowrap"
          >
            <span>查看策略验证</span>
            <ArrowRight className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      ) : (
        <div className={cn('grid gap-2.5', promotedStrategies.length > 1 && 'lg:grid-cols-2')}>
          {promotedStrategies.map((strategy, idx) => {
            const sigQuery = signalQueries[idx]
            const sig = sigQuery?.data
            const objMeta = STRATEGY_OBJECTIVE_META[strategy.objective_enum]
            const strategyName = readStrategyName(strategy)

            return (
              <article
                key={`${strategy.key}-v${strategy.version}`}
                aria-label={`策略暴露 ${strategy.key}`}
                className={cn(
                  'flex flex-col gap-2 rounded-lg border p-3 text-xs',
                  sig && !sig.complete
                    ? 'border-red-300 bg-red-50/30'
                    : sig?.stale
                      ? 'border-amber-300 bg-amber-50/25'
                      : 'border-neutral-200 bg-background',
                )}
              >
                {/* Strategy Header */}
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                    <span className="truncate font-mono font-semibold text-foreground">{strategy.key}</span>
                    <span className="rounded bg-neutral-100 px-1 py-0 font-mono text-[10px] text-foreground tabular-nums">
                      v{strategy.version}
                    </span>
                    <span className={cn('rounded border px-1.5 py-0 text-[10px] font-medium', objMeta.chip)}>
                      {objMeta.shortLabel}
                    </span>
                  </div>

                  {sigQuery?.isPending ? (
                    <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      信号计算中…
                    </span>
                  ) : sig ? (
                    <div className="flex flex-wrap items-center gap-1 text-[10px] font-medium">
                      <span
                        className={cn(
                          'inline-flex items-center gap-0.5 rounded px-1.5 py-0.5',
                          sig.complete ? 'bg-emerald-100 text-emerald-950' : 'bg-red-100 text-red-900',
                        )}
                      >
                        {sig.complete ? (
                          <CheckCircle2 className="h-2.5 w-2.5" aria-hidden="true" />
                        ) : (
                          <AlertTriangle className="h-2.5 w-2.5" aria-hidden="true" />
                        )}
                        <span>{sig.complete ? 'complete=true' : 'complete=false'}</span>
                      </span>
                      <span
                        className={cn(
                          'rounded px-1.5 py-0.5',
                          sig.actionable ? 'bg-emerald-100 text-emerald-950' : 'bg-neutral-200 text-neutral-800',
                        )}
                      >
                        {sig.actionable ? 'actionable=true' : 'actionable=false'}
                      </span>
                      {sig.stale && (
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-950">stale=true</span>
                      )}
                    </div>
                  ) : null}
                </div>

                <div className="font-medium text-foreground">{strategyName}</div>

                {sigQuery?.isError && (
                  <div role="alert" className="rounded border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] text-red-900">
                    实时信号读取失败：{sigQuery.error instanceof Error ? sigQuery.error.message : '未知错误'}
                  </div>
                )}

                {sig && !sig.complete && (
                  <div
                    role="alert"
                    className="flex flex-col gap-1 rounded border border-red-300 bg-red-50/90 px-2.5 py-1.5 text-[11px] text-red-950"
                  >
                    <div className="flex items-center gap-1 font-semibold">
                      <ShieldAlert className="h-3.5 w-3.5 shrink-0 text-red-700" aria-hidden="true" />
                      <span>Fail-Closed（数据未齐）：sleeve_exposure=null，严禁沿用前值</span>
                    </div>
                    {sig.missing_reasons.length > 0 && (
                      <div className="flex flex-wrap gap-1.5 text-[10px]">
                        {sig.missing_reasons.map((mr) => (
                          <span key={mr.code} className="rounded bg-red-100/80 px-1.5 py-0 font-mono">
                            {mr.code}: {mr.label}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {sig && (
                  <>
                    {/* Compact Exposure & Session Strip */}
                    <div className="flex flex-wrap items-baseline justify-between gap-2 rounded border bg-neutral-50/70 px-2.5 py-1.5 tabular-nums">
                      <div className="flex flex-wrap items-baseline gap-2">
                        <span className="text-[11px] text-muted-foreground">组合目标暴露</span>
                        <span className="text-sm font-semibold text-foreground">
                          {sig.sleeve_exposure != null ? fmtExposurePct(sig.sleeve_exposure) : 'null'}
                        </span>
                        {sig.prev_sleeve_exposure != null && (
                          <span className="text-[11px] text-muted-foreground">
                            前日 {fmtExposurePct(sig.prev_sleeve_exposure)}
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted-foreground">
                        <span className="font-mono text-foreground">
                          {sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}
                        </span>
                        {sig.trial && (
                          <span className="inline-flex items-center gap-0.5 text-emerald-800">
                            <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                            <span>Trial #{sig.trial.trial_id}</span>
                          </span>
                        )}
                      </div>
                    </div>

                    {/* Per-Leg Target Weights & Raw-Price ATR Reference Stops */}
                    {sig.legs.length > 0 && (
                      <div className="overflow-x-auto rounded border bg-background">
                        <table className="w-full text-[11px] tabular-nums">
                          <thead className="border-b bg-neutral-50/60 text-[10px] text-muted-foreground">
                            <tr>
                              <th className="px-2 py-1 text-left font-normal">标的</th>
                              <th className="px-2 py-1 text-right font-normal">目标权重</th>
                              <th className="px-2 py-1 text-left font-normal">状态</th>
                              <th className="px-2 py-1 text-left font-normal">原始价 ATR 参考止损</th>
                            </tr>
                          </thead>
                          <tbody>
                            {sig.legs.map((leg) => (
                              <tr key={leg.symbol} className="border-b last:border-b-0">
                                <td className="px-2 py-1 font-mono font-semibold text-foreground">{leg.symbol}</td>
                                <td className="px-2 py-1 text-right font-medium text-foreground">
                                  {fmtExposurePct(leg.weight)}
                                  {leg.prev_weight != null && (
                                    <span className="ml-1 text-[10px] font-normal text-muted-foreground">
                                      (前 {fmtExposurePct(leg.prev_weight)})
                                    </span>
                                  )}
                                </td>
                                <td className="px-2 py-1">
                                  <span
                                    className={cn(
                                      'rounded px-1 py-0 text-[10px] font-medium',
                                      leg.weight > 0
                                        ? 'bg-emerald-50 text-emerald-900'
                                        : leg.state.code.includes('stopped')
                                          ? 'bg-red-50 text-red-900'
                                          : 'bg-neutral-100 text-neutral-700',
                                    )}
                                  >
                                    {leg.state.label}
                                  </span>
                                </td>
                                <td className="px-2 py-1 font-mono text-[10px] text-muted-foreground">
                                  {leg.reference_stop ? (
                                    <span
                                      title={`${leg.reference_stop.price_basis_enum.label} · 生效日 ${leg.reference_stop.valid_for_session}`}
                                    >
                                      <strong className="text-foreground">
                                        {fmtFixed(leg.reference_stop.level_raw, 2)}
                                      </strong>{' '}
                                      (HWM {fmtFixed(leg.reference_stop.hwm_raw, 2)} − {leg.reference_stop.k_atr}×ATR(
                                      {leg.reference_stop.atr_window}))
                                    </span>
                                  ) : (
                                    '—'
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}

                {/* Footer Action Link */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-1.5 text-[11px] text-muted-foreground">
                  <span className="font-mono text-[10px]">
                    {sig
                      ? `${sig.return_basis_enum.label} · ${sig.fill_convention}`
                      : `spec_hash #${strategy.spec_hash.slice(0, 12)}`}
                  </span>
                  <button
                    type="button"
                    onClick={() => onInspectStrategy(strategy.key, strategy.version)}
                    className="inline-flex items-center gap-1 font-medium text-sky-800 hover:underline"
                  >
                    <span>详情与历史回放</span>
                    <ArrowRight className="h-3 w-3" aria-hidden="true" />
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}
