import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Radio, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { strategySignalQuery } from '@/api/queries'
import { CATEGORICAL_8, CHART_COLORS } from '@/components/charts/chartTheme'
import { Disclosure } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtExposurePct, fmtFixed } from './strategyHelpers'

function ExposureArcGauge({
  exposure,
  prevExposure,
  complete,
}: {
  exposure: number | null
  prevExposure: number | null
  complete: boolean
}) {
  const clamped = exposure != null && Number.isFinite(exposure) ? Math.max(0, Math.min(1, exposure)) : 0
  const prevClamped =
    prevExposure != null && Number.isFinite(prevExposure) ? Math.max(0, Math.min(1, prevExposure)) : null

  const cx = 74
  const cy = 66
  const r = 52
  const arcLen = Math.PI * r
  const activeLen = complete ? clamped * arcLen : 0

  // Compute prev tick mark position on upper semicircle (angle PI -> 0)
  const prevTick =
    prevClamped != null
      ? (() => {
          const angle = Math.PI * (1 - prevClamped)
          return {
            x1: cx + Math.cos(angle) * (r - 8),
            y1: cy - Math.sin(angle) * (r - 8),
            x2: cx + Math.cos(angle) * (r + 7),
            y2: cy - Math.sin(angle) * (r + 7),
          }
        })()
      : null

  const deltaPp =
    complete && exposure != null && prevExposure != null && Number.isFinite(exposure) && Number.isFinite(prevExposure)
      ? (exposure - prevExposure) * 100
      : null

  return (
    <div className="flex flex-col items-center justify-center">
      <svg
        role="img"
        aria-label="组合目标暴露仪表盘"
        width={148}
        height={80}
        viewBox="0 0 148 80"
        className="overflow-visible"
      >
        {/* Background track */}
        <path
          d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
          fill="none"
          stroke={complete ? 'rgba(148,163,184,0.18)' : 'rgba(251,113,133,0.32)'}
          strokeWidth="10"
          strokeLinecap="round"
          strokeDasharray={complete ? undefined : '4 4'}
        />
        {/* Active exposure fill arc */}
        {complete && (
          <path
            data-gauge-fill="true"
            d={`M ${cx - r} ${cy} A ${r} ${r} 0 0 1 ${cx + r} ${cy}`}
            fill="none"
            stroke={clamped > 0 ? CHART_COLORS.exposureLine : '#64748B'}
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={`${activeLen.toFixed(1)} ${arcLen.toFixed(1)}`}
          />
        )}
        {/* Previous session tick marker */}
        {complete && prevTick && (
          <line
            x1={prevTick.x1}
            y1={prevTick.y1}
            x2={prevTick.x2}
            y2={prevTick.y2}
            stroke="#FBBF24"
            strokeWidth="2"
            strokeLinecap="round"
          />
        )}
        <text
          x={cx}
          y={cy - 14}
          textAnchor="middle"
          fontSize="16"
          fontWeight="700"
          fontFamily="ui-monospace, monospace"
          fill={complete ? CHART_COLORS.primaryText : CHART_COLORS.neg}
        >
          {exposure != null ? fmtExposurePct(exposure) : 'null'}
        </text>
        <text
          x={cx}
          y={cy + 2}
          textAnchor="middle"
          fontSize="9.5"
          fontFamily="ui-monospace, monospace"
          fill={CHART_COLORS.axisText}
        >
          {!complete
            ? 'FAIL-CLOSED'
            : deltaPp != null
              ? Math.abs(deltaPp) < 0.05
                ? '较前日 持平'
                : `较前日 ${deltaPp > 0 ? '+' : ''}${deltaPp.toFixed(1)}pp`
              : '目标总暴露'}
        </text>
        <text x={cx - r} y={cy + 13} textAnchor="middle" fontSize="8.5" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
          0%
        </text>
        <text x={cx + r} y={cy + 13} textAnchor="middle" fontSize="8.5" fontFamily="ui-monospace, monospace" fill={CHART_COLORS.axisText}>
          100%
        </text>
      </svg>
    </div>
  )
}

export function StrategySignalCard({
  strategyId,
  strategyKey,
  version,
}: {
  strategyId: number
  strategyKey: string
  version: number
}) {
  const { openQuickFact } = useQuickFact()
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

  const totalLegWeight = sig ? sig.legs.reduce((acc, l) => acc + Math.max(0, l.weight), 0) : 0
  const cashWeight = sig && sig.complete ? Math.max(0, 1 - totalLegWeight) : 0

  return (
    <section aria-label="实时只读信号契约预览" className="flex flex-col gap-3">
      {/* Header & Stateless as_of Replay Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-surface px-3 py-2 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <Radio className="h-4 w-4 text-info" aria-hidden="true" />
          <span className="font-semibold text-foreground" title="信号契约：target_exposure/1">
            无状态只读目标暴露信号
          </span>
          <span
            title="底层数据库只读隔离 (PRAGMA query_only = ON)"
            className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[10px] text-muted-foreground"
          >
            只读隔离 · 仅输出归一化目标暴露与原始价参考止损，零下单/股数字段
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
              className="h-7 w-36 rounded-md border border-border bg-inset px-2 font-mono text-[11px] text-foreground placeholder:text-muted-foreground/60 outline-none focus:border-sky-400/60"
            />
          </label>
          <button
            type="button"
            onClick={handleApplyAsOf}
            className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-elevated px-2.5 text-xs font-medium text-foreground transition-colors hover:bg-hover"
          >
            <span>回放</span>
          </button>
          {appliedAsOf && (
            <button
              type="button"
              onClick={handleResetLatest}
              className="inline-flex h-7 items-center rounded-md border border-border bg-inset px-2 text-xs text-muted-foreground transition-colors hover:text-foreground"
            >
              重置最新
            </button>
          )}
        </div>
      </div>

      {signalQuery.isPending && (
        <div className="rounded-lg border border-border bg-surface p-6 text-center text-xs text-muted-foreground">
          正在无状态计算 {strategyKey} v{version} 的实时目标暴露信号…
        </div>
      )}

      {signalQuery.isError && (
        <div role="alert" className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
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
              className="flex flex-col gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 p-3 text-xs text-rose-200"
            >
              <div className="flex items-center gap-1.5 font-semibold text-rose-100">
                <ShieldAlert className="h-4 w-4 shrink-0 text-neg" aria-hidden="true" />
                <span>
                  Fail-Closed 数据未齐（complete=false）：sleeve_exposure=null，actionable=false，严禁下游沿用前值或执行调仓
                </span>
              </div>
              {sig.missing_reasons.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-5 text-[11px] text-rose-200/90">
                  {sig.missing_reasons.map((mr) => (
                    <li key={mr.code}>
                      <code className="font-mono font-medium text-rose-100">{mr.code}</code>：{mr.label}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {/* Institutional Exposure Gauge + Constituent Stacked Weight Bar */}
          <div className="grid gap-3 rounded-lg border border-border bg-surface p-3 md:grid-cols-[180px_minmax(0,1fr)]">
            <div className="flex flex-col items-center justify-center rounded-md border border-border bg-inset px-2 py-2">
              <ExposureArcGauge
                exposure={sig.sleeve_exposure}
                prevExposure={sig.prev_sleeve_exposure}
                complete={sig.complete}
              />
            </div>

            <div className="flex flex-col justify-between gap-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] font-semibold text-foreground">成分标的归一化目标权重分布</div>
                  <div className="mt-0.5 text-[10px] text-muted-foreground tabular-nums">
                    {sig.return_basis_enum.label} · {sig.fill_convention}
                    {sig.prev_sleeve_exposure != null && ` · 前日总暴露 ${fmtExposurePct(sig.prev_sleeve_exposure)}`}
                  </div>
                </div>
                <span className="font-mono text-[10px] text-muted-foreground tabular-nums">
                  {sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}
                </span>
              </div>

              {/* Horizontal Stacked Weight Bar */}
              <div className="space-y-1.5">
                <div
                  role="img"
                  aria-label="成分标的权重堆叠条"
                  className="flex h-4 w-full overflow-hidden rounded border border-border bg-inset"
                >
                  {sig.complete ? (
                    <>
                      {sig.legs
                        .filter((l) => l.weight > 0)
                        .map((leg, idx) => (
                          <div
                            key={leg.symbol}
                            style={{
                              width: `${Math.min(100, leg.weight * 100)}%`,
                              backgroundColor: CATEGORICAL_8[idx % CATEGORICAL_8.length],
                            }}
                            title={`${leg.symbol}: ${fmtExposurePct(leg.weight)}`}
                            className="h-full border-r border-canvas/60 last:border-r-0"
                          />
                        ))}
                      {cashWeight > 0.001 && (
                        <div
                          style={{
                            width: `${Math.min(100, cashWeight * 100)}%`,
                            backgroundColor: 'rgba(148, 163, 184, 0.2)',
                          }}
                          title={`现金 (${sig.cost_assumptions.cash_yield}): ${fmtExposurePct(cashWeight)}`}
                          className="h-full"
                        />
                      )}
                    </>
                  ) : (
                    <div className="flex h-full w-full items-center justify-center bg-rose-500/15 font-mono text-[10px] text-rose-300">
                      FAIL-CLOSED · 无有效权重分布
                    </div>
                  )}
                </div>

                {/* Clickable Weight Chips -> QuickFactDrawer */}
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] tabular-nums">
                  {sig.legs.map((leg, idx) => (
                    <button
                      key={leg.symbol}
                      type="button"
                      onClick={() => openQuickFact(leg.symbol)}
                      className="inline-flex items-center gap-1 rounded border border-border bg-inset px-1.5 py-0.5 font-mono text-foreground transition-colors hover:border-sky-400/50 hover:bg-hover"
                    >
                      <span
                        aria-hidden="true"
                        className="h-2 w-2 rounded-xs"
                        style={{
                          backgroundColor:
                            leg.weight > 0 ? CATEGORICAL_8[idx % CATEGORICAL_8.length] : 'rgba(148,163,184,0.35)',
                        }}
                      />
                      <span className="font-semibold text-sky-300">{leg.symbol}</span>
                      <span>{fmtExposurePct(leg.weight)}</span>
                    </button>
                  ))}
                  {sig.complete && (
                    <span className="inline-flex items-center gap-1 rounded border border-border/70 bg-inset/60 px-1.5 py-0.5 font-mono text-muted-foreground">
                      <span
                        aria-hidden="true"
                        className="h-2 w-2 rounded-xs"
                        style={{ backgroundColor: 'rgba(148,163,184,0.35)' }}
                      />
                      <span>现金 ({sig.cost_assumptions.cash_yield}) {fmtExposurePct(cashWeight)}</span>
                    </span>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* Top Signal Summary Cards */}
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            <div className="rounded-lg border border-border bg-surface p-2.5">
              <div className="text-[11px] text-muted-foreground">归一化组合目标暴露</div>
              <div className="mt-1 flex items-baseline gap-2 tabular-nums">
                <span className="font-mono text-lg font-semibold text-foreground">
                  {sig.sleeve_exposure != null ? fmtExposurePct(sig.sleeve_exposure) : 'null'}
                </span>
                {sig.prev_sleeve_exposure != null && (
                  <span className="font-mono text-[11px] text-muted-foreground">
                    前日 {fmtExposurePct(sig.prev_sleeve_exposure)}
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                {sig.return_basis_enum.label} · {sig.fill_convention}
              </div>
            </div>

            <div className="rounded-lg border border-border bg-surface p-2.5">
              <div className="text-[11px] text-muted-foreground">执行资质与数据完整性</div>
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] font-medium">
                <span
                  className={cn(
                    'inline-flex items-center gap-0.5 rounded border px-1.5 py-0.5 font-mono text-[10px]',
                    sig.complete
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : 'border-rose-500/35 bg-rose-500/15 text-rose-300',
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
                    'rounded border px-1.5 py-0.5 font-mono text-[10px]',
                    sig.actionable
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                      : 'border-border bg-elevated text-slate-300',
                  )}
                >
                  {sig.actionable ? 'actionable=true' : 'actionable=false'}
                </span>
                {sig.stale && (
                  <span className="rounded border border-amber-500/35 bg-amber-500/15 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                    stale=true
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                stability={sig.stability} · {sig.engine_version}
              </div>
            </div>

            <div className="rounded-lg border border-border bg-surface p-2.5">
              <div className="text-[11px] text-muted-foreground">信号时间锚点</div>
              <div className="mt-1 font-mono text-xs font-semibold text-foreground tabular-nums">
                {sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}
              </div>
              <div className="mt-0.5 text-[10px] text-muted-foreground">
                确立口径：{sig.signal_basis} · data_hash{' '}
                <code className="font-mono text-slate-300" title={sig.data_hash ?? undefined}>
                  {sig.data_hash ? sig.data_hash.replace(/^sha256:/, '').slice(0, 12) : 'null'}
                </code>
              </div>
            </div>

            <div className="rounded-lg border border-border bg-surface p-2.5">
              <div className="text-[11px] text-muted-foreground">账本血缘溯源</div>
              {sig.trial ? (
                <>
                  <div className="mt-1 flex items-center gap-1 text-xs font-medium text-foreground">
                    <ShieldCheck className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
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
          <div className="overflow-x-auto rounded-lg border border-border bg-surface">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-inset/70 px-3 py-1.5 text-[11px]">
              <span className="font-medium text-foreground">单腿归一化目标权重与客观参考止损位</span>
              <span className="font-mono text-muted-foreground tabular-nums">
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
                <thead className="border-b border-border bg-inset text-[11px] text-muted-foreground">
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
                    <tr key={leg.symbol} className="border-b border-border/60 last:border-b-0 hover:bg-hover/60">
                      <td className="px-3 py-2 font-mono font-semibold">
                        <button
                          type="button"
                          onClick={() => openQuickFact(leg.symbol)}
                          className="text-sky-300 underline-offset-2 hover:underline"
                        >
                          {leg.symbol}
                        </button>
                      </td>
                      <td className="px-2 py-2 text-right font-mono font-medium text-foreground">
                        {fmtExposurePct(leg.weight)}
                      </td>
                      <td className="px-2 py-2 text-right font-mono text-muted-foreground">
                        {leg.prev_weight != null ? fmtExposurePct(leg.prev_weight) : '—'}
                      </td>
                      <td className="px-2 py-2">
                        <span
                          className={cn(
                            'rounded border px-1.5 py-0.5 text-[10px] font-medium',
                            leg.weight > 0
                              ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300'
                              : leg.state.code.includes('stopped')
                                ? 'border-rose-500/35 bg-rose-500/15 text-rose-300'
                                : 'border-border bg-elevated text-slate-300',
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
                              className="rounded border border-border bg-inset px-1.5 py-0 text-[10px] text-slate-200"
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
                              <code className="font-mono text-slate-300">{leg.reference_stop.price_basis_enum.code}</code>）·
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
            <pre className="max-h-72 overflow-auto bg-inset p-3 font-mono text-[11px] leading-relaxed text-slate-200">
              {JSON.stringify(sig, null, 2)}
            </pre>
          </Disclosure>
        </>
      )}
    </section>
  )
}
