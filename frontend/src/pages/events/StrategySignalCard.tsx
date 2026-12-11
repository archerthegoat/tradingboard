import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Radio, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { strategySignalQuery } from '@/api/queries'
import { Disclosure } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { fmtExposurePct, fmtFixed } from './strategyHelpers'

export function StrategySignalCard({
  strategyId,
  strategyKey,
  version,
}: {
  strategyId: number
  strategyKey: string
  version: number
}) {
  const [asOfDraft, setAsOfDraft] = useState('')
  const [appliedAsOf, setAppliedAsOf] = useState<string | null>(null)

  const signalQuery = useQuery({
    ...strategySignalQuery(strategyId, appliedAsOf),
    enabled: strategyId > 0,
  })

  const sig = signalQuery.data

  const handleApplyAsOf = () => {
    const trimmed = asOfDraft.trim()
    setAppliedAsOf(trimmed || null)
  }

  const handleResetLatest = () => {
    setAsOfDraft('')
    setAppliedAsOf(null)
  }

  return (
    <section aria-label="实时只读信号契约预览" className="flex flex-col gap-3">
      {/* Header & Stateless as_of Replay Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-background px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <Radio className="h-4 w-4 text-sky-700" aria-hidden="true" />
          <span className="font-semibold text-foreground">
            无状态只读信号 · <code className="font-mono">target_exposure/1</code>
          </span>
          <span className="rounded bg-neutral-100 px-1.5 py-0.5 text-[10px] text-muted-foreground">
            PRAGMA query_only = ON · 仅输出归一化目标暴露与原始价参考止损，零下单/股数字段
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <label className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
            <span>历史回放 as_of</span>
            <input
              type="text"
              value={asOfDraft}
              onChange={(e) => setAsOfDraft(e.target.value)}
              placeholder="YYYY-MM-DD（空=最新）"
              aria-label="信号回放日期 as_of"
              className="h-7 w-36 rounded-md border bg-background px-2 font-mono text-[11px] text-foreground outline-none focus:border-neutral-500"
            />
          </label>
          <button
            type="button"
            onClick={handleApplyAsOf}
            className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2 text-xs font-medium text-foreground hover:bg-neutral-50"
          >
            <span>回放</span>
          </button>
          {appliedAsOf && (
            <button
              type="button"
              onClick={handleResetLatest}
              className="inline-flex h-7 items-center rounded-md border bg-background px-2 text-xs text-muted-foreground hover:text-foreground"
            >
              重置最新
            </button>
          )}
          <button
            type="button"
            onClick={() => void signalQuery.refetch()}
            disabled={signalQuery.isFetching}
            aria-label="刷新信号"
            className="inline-flex h-7 items-center gap-1 rounded-md border bg-background px-2 text-xs text-muted-foreground hover:text-foreground disabled:opacity-50"
          >
            <RefreshCw className={cn('h-3 w-3', signalQuery.isFetching && 'animate-spin')} aria-hidden="true" />
            <span>刷新</span>
          </button>
        </div>
      </div>

      {signalQuery.isPending && (
        <div className="rounded-lg border bg-background p-6 text-center text-xs text-muted-foreground">
          正在无状态计算 {strategyKey} v{version} 的 target_exposure/1 信号…
        </div>
      )}

      {signalQuery.isError && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50/70 p-3 text-xs text-red-900">
          信号读取失败：{signalQuery.error.message}
        </div>
      )}

      {sig && (
        <>
          {/* Fail-Closed Alert when complete=false */}
          {!sig.complete && (
            <div
              role="alert"
              aria-label="失败闭环告警"
              className="flex flex-col gap-1.5 rounded-lg border border-red-300 bg-red-50/80 p-3 text-xs text-red-950"
            >
              <div className="flex items-center gap-1.5 font-semibold">
                <ShieldAlert className="h-4 w-4 shrink-0 text-red-700" aria-hidden="true" />
                <span>
                  Fail-Closed 数据未齐（complete=false）：sleeve_exposure=null，actionable=false，严禁下游沿用前值或执行调仓
                </span>
              </div>
              {sig.missing_reasons.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-5 text-[11px]">
                  {sig.missing_reasons.map((mr) => (
                    <li key={mr.code}>
                      <code className="font-mono font-medium">{mr.code}</code>：{mr.label}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {/* Top Signal Summary Cards */}
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            <div className="rounded-lg border bg-background p-2.5">
              <div className="text-[11px] text-muted-foreground">归一化组合目标暴露</div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="text-lg font-semibold text-foreground">
                  {sig.sleeve_exposure != null ? fmtExposurePct(sig.sleeve_exposure) : 'null'}
                </span>
                {sig.prev_sleeve_exposure != null && (
                  <span className="text-[11px] text-muted-foreground">
                    前日 {fmtExposurePct(sig.prev_sleeve_exposure)}
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                {sig.return_basis_enum.label} · {sig.fill_convention}
              </div>
            </div>

            <div className="rounded-lg border bg-background p-2.5">
              <div className="text-[11px] text-muted-foreground">执行资质与数据完整性</div>
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] font-medium">
                <span
                  className={cn(
                    'inline-flex items-center gap-0.5 rounded px-1.5 py-0.5',
                    sig.complete ? 'bg-emerald-100 text-emerald-950' : 'bg-red-100 text-red-900',
                  )}
                >
                  {sig.complete ? (
                    <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
                  ) : (
                    <AlertTriangle className="h-3 w-3" aria-hidden="true" />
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
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                stability={sig.stability} · {sig.engine_version}
              </div>
            </div>

            <div className="rounded-lg border bg-background p-2.5">
              <div className="text-[11px] text-muted-foreground">信号时间锚点</div>
              <div className="mt-1 font-mono text-xs font-semibold text-foreground tabular-nums">
                {sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                确立口径：{sig.signal_basis} · data_hash{' '}
                <code className="font-mono" title={sig.data_hash ?? undefined}>
                  {sig.data_hash ? sig.data_hash.replace(/^sha256:/, '').slice(0, 12) : 'null'}
                </code>
              </div>
            </div>

            <div className="rounded-lg border bg-background p-2.5">
              <div className="text-[11px] text-muted-foreground">账本血缘溯源</div>
              {sig.trial ? (
                <>
                  <div className="mt-1 flex items-center gap-1 text-xs font-medium text-foreground">
                    <ShieldCheck className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                    <span>
                      Trial #{sig.trial.trial_id} · {sig.trial.verdict_enum.label}
                    </span>
                  </div>
                  <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                    {sig.trial.oos_status_enum.label} · 窥探 {sig.trial.peeks_used}/3 ·{' '}
                    {sig.trial.promoted ? '已晋升' : '未晋升'}
                  </div>
                </>
              ) : (
                <div className="mt-1 text-xs text-muted-foreground">尚无已入账试验记录</div>
              )}
            </div>
          </div>

          {/* Per-Leg Allocation & Raw-Price Reference Stop Table */}
          <div className="overflow-x-auto rounded-lg border bg-background">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b bg-neutral-50/70 px-3 py-1.5 text-[11px]">
              <span className="font-medium text-foreground">单腿归一化目标权重与客观参考止损位</span>
              <span className="text-muted-foreground tabular-nums">
                摩擦假设：佣 {sig.cost_assumptions.commission_bps} / 差 {sig.cost_assumptions.spread_bps} / 滑{' '}
                {sig.cost_assumptions.slippage_bps} bps · 现金计息 {sig.cost_assumptions.cash_yield}
              </span>
            </div>
            {sig.legs.length === 0 ? (
              <div className="p-4 text-center text-xs text-muted-foreground">
                当前信号未输出持仓腿（可能为 fail-closed 态或空列表）。
              </div>
            ) : (
              <table className="w-full text-xs tabular-nums">
                <thead className="border-b bg-neutral-50/40 text-[11px] text-muted-foreground">
                  <tr>
                    <th className="px-3 py-1.5 text-left font-normal">标的</th>
                    <th className="px-2 py-1.5 text-right font-normal">目标权重</th>
                    <th className="px-2 py-1.5 text-right font-normal">前日权重</th>
                    <th className="px-2 py-1.5 text-left font-normal">状态</th>
                    <th className="px-2 py-1.5 text-left font-normal">触发原因码</th>
                    <th className="px-3 py-1.5 text-left font-normal">原始交易价参考止损（ATR Trail）</th>
                  </tr>
                </thead>
                <tbody>
                  {sig.legs.map((leg) => (
                    <tr key={leg.symbol} className="border-b last:border-b-0">
                      <td className="px-3 py-2 font-mono font-semibold text-foreground">{leg.symbol}</td>
                      <td className="px-2 py-2 text-right font-medium text-foreground">
                        {fmtExposurePct(leg.weight)}
                      </td>
                      <td className="px-2 py-2 text-right text-muted-foreground">
                        {leg.prev_weight != null ? fmtExposurePct(leg.prev_weight) : '—'}
                      </td>
                      <td className="px-2 py-2">
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 text-[10px] font-medium',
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
                      <td className="px-2 py-2">
                        <div className="flex flex-wrap gap-1">
                          {leg.reason_codes.map((rc) => (
                            <span
                              key={rc.code}
                              title={rc.code}
                              className="rounded border border-neutral-200 bg-neutral-50 px-1.5 py-0 text-[10px] text-neutral-800"
                            >
                              {rc.label}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        {leg.reference_stop ? (
                          <div className="space-y-0.5 text-[11px]">
                            <div className="font-mono font-medium text-foreground">
                              止损位 {fmtFixed(leg.reference_stop.level_raw, 2)}（HWM{' '}
                              {fmtFixed(leg.reference_stop.hwm_raw, 2)} − {leg.reference_stop.k_atr}×ATR(
                              {leg.reference_stop.atr_window})={fmtFixed(leg.reference_stop.atr_value, 2)}）
                            </div>
                            <div className="text-[10px] text-muted-foreground">
                              {leg.reference_stop.price_basis_enum.label}（
                              <code className="font-mono">{leg.reference_stop.price_basis_enum.code}</code>）·
                              收盘触发 · 生效日 {leg.reference_stop.valid_for_session}
                            </div>
                          </div>
                        ) : (
                          <span className="text-[11px] text-muted-foreground">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          <Disclosure
            ariaLabel="target_exposure/1 原始 JSON 契约"
            label="查看 target_exposure/1 规范 JSON 载荷"
            summary={`strategy_id=${sig.strategy_id} · spec_hash=${sig.strategy_spec_hash.slice(0, 12)}`}
          >
            <pre className="max-h-72 overflow-auto bg-neutral-50 p-3 font-mono text-[11px] leading-relaxed text-neutral-800">
              {JSON.stringify(sig, null, 2)}
            </pre>
          </Disclosure>
        </>
      )}
    </section>
  )
}
