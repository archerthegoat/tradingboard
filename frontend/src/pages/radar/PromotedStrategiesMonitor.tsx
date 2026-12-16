import { useQueries } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, CheckCircle2, Lock, Radio, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import { type StrategyRecordModel, type TargetExposureSignalResponse, strategySignalQuery } from '@/api/queries'
import { DARK_HATCHED_NA_STYLE } from '@/components/charts/chartTheme'
import { DataTable, type DataTableColumn, Section, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { fmtFixed, isNum } from '@/pages/market/marketFormat'

const OBJECTIVE_META: Record<string, { shortLabel: string; tone: StatusBadgeTone }> = {
  risk_adjusted: { shortLabel: '风险调整', tone: 'info' },
  drawdown_protection: { shortLabel: '回撤保护', tone: 'warn' },
  dip_buy: { shortLabel: '抄底投放', tone: 'pos' },
  total_return: { shortLabel: '总收益', tone: 'neutral' },
}

const fmtExp = (v: number | null | undefined) => (isNum(v) ? `${(v * 100).toFixed(1)}%` : '—')
const clampPct = (v: number) => Math.max(0, Math.min(100, v * 100))

function strategyTitle(s: StrategyRecordModel): string {
  const n = (s.definition as { name?: unknown } | undefined)?.name
  return typeof n === 'string' && n.trim() ? n.trim() : s.key
}

export function PromotedStrategiesMonitor({
  promotedStrategies, isPending, isError, errorMessage, chainValid, chainErrors, onInspectStrategy, onOpenStrategiesLab,
}: {
  promotedStrategies: StrategyRecordModel[]; isPending: boolean; isError: boolean; errorMessage?: string
  chainValid?: boolean; chainErrors?: string[]
  onInspectStrategy: (key: string, version: number) => void; onOpenStrategiesLab: () => void
}) {
  const { openQuickFact } = useQuickFact()
  const signalQueries = useQueries({
    queries: promotedStrategies.map((s) => ({ ...strategySignalQuery(s.id), enabled: s.id > 0 })),
  })

  const legColumns = useMemo<DataTableColumn<TargetExposureSignalResponse['legs'][number]>[]>(
    () => [
      {
        id: 'sym',
        header: '标的',
        render: (leg) => (
          <button type="button" onClick={() => openQuickFact(leg.symbol)} title={`打开 ${leg.symbol} 标的速览`} className="font-mono font-semibold text-primary hover:text-info hover:underline">
            {leg.symbol}
          </button>
        ),
      },
      {
        id: 'w',
        header: '目标权重',
        numeric: true,
        render: (leg) => (
          <span className="font-medium text-primary">
            {fmtExp(leg.weight)}
            {leg.prev_weight != null && <span className="ml-1.5 text-xs font-normal text-muted">(前 {fmtExp(leg.prev_weight)})</span>}
          </span>
        ),
      },
      {
        id: 'st',
        header: '状态',
        render: (leg) => <StatusBadge tone={leg.weight > 0 ? 'pos' : leg.state.code.includes('stopped') ? 'neg' : 'neutral'}>{leg.state.label}</StatusBadge>,
      },
      {
        id: 'stop',
        header: 'ATR 参考止损价',
        numeric: true,
        render: (leg) =>
          leg.reference_stop ? (
            <span title={`${leg.reference_stop.price_basis_enum.label} · HWM ${fmtFixed(leg.reference_stop.hwm_raw)} − ${leg.reference_stop.k_atr}×ATR(${leg.reference_stop.atr_window}) · 生效日 ${leg.reference_stop.valid_for_session}`}>
              {fmtFixed(leg.reference_stop.level_raw, 2)}
            </span>
          ) : <span className="text-muted">—</span>,
      },
    ],
    [openQuickFact],
  )

  return (
    <Section
      ariaLabel="已晋升策略实时暴露监控"
      title={<span className="inline-flex items-center gap-2"><Radio className="h-4 w-4 text-info" aria-hidden="true" /><span>已晋升策略实时暴露</span></span>}
      subtitle={`已晋升生效 ${promotedStrategies.length} 项`}
      actions={promotedStrategies.length > 0 ? (
        <button type="button" onClick={onOpenStrategiesLab} className="inline-flex items-center gap-1 text-xs font-medium text-info hover:underline whitespace-nowrap">
          <span>策略验证实验室</span><ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      ) : undefined}
      surface
    >
      {chainValid === false && (
        <div role="alert" className="flex flex-col gap-1 rounded-md border border-rose-500/30 bg-rose-500/12 px-3 py-2.5 text-xs text-neg">
          <div className="flex items-center gap-1.5 font-semibold"><ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />策略试验账本哈希链校验异常，信号可信度已受限</div>
          {chainErrors && chainErrors.length > 0 && <ul className="list-disc pl-4">{chainErrors.map((e) => <li key={e}>{e}</li>)}</ul>}
        </div>
      )}

      {isError ? (
        <div role="alert" className="rounded-md border border-rose-500/30 bg-rose-500/12 px-3 py-2.5 text-table text-neg">策略实时信号列表读取失败：{errorMessage ?? '请检查本地服务'}</div>
      ) : isPending ? (
        <div role="status" aria-busy="true" className="rounded-md border border-dashed border-border bg-canvas px-3 py-3 text-xs text-secondary">正在读取已晋升策略实时暴露…</div>
      ) : promotedStrategies.length === 0 ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed border-border-strong bg-canvas px-3.5 py-3 text-table text-secondary">
          <span className="inline-flex items-center gap-2"><Lock className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />当前暂无已晋升策略 · 全部策略处于 Dev 探索阶段，OOS 仍处于封存状态</span>
          <Link to="/quant?tab=strategies" className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-info hover:underline">查看策略验证 <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" /></Link>
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          {promotedStrategies.map((strategy, idx) => {
            const sigQ = signalQueries[idx]
            const sig = sigQ?.data
            const obj = OBJECTIVE_META[strategy.objective_enum] ?? OBJECTIVE_META.total_return!
            const expPct = sig?.sleeve_exposure != null ? clampPct(sig.sleeve_exposure) : null
            const prevPct = sig?.prev_sleeve_exposure != null ? clampPct(sig.prev_sleeve_exposure) : null
            const deltaPp = sig?.sleeve_exposure != null && sig?.prev_sleeve_exposure != null ? (sig.sleeve_exposure - sig.prev_sleeve_exposure) * 100 : null

            return (
              <article
                key={`${strategy.key}-v${strategy.version}`}
                aria-label={`策略暴露 ${strategy.key}`}
                className={cn('flex flex-col gap-3 rounded-lg border p-3.5 text-table', sig && !sig.complete ? 'border-rose-500/35 bg-rose-500/8' : sig?.stale ? 'border-amber-500/35 bg-amber-500/8' : 'border-border bg-canvas')}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="truncate font-semibold text-primary">{strategyTitle(strategy)}</span>
                    <span className="font-mono text-xs text-muted">{strategy.key} v{strategy.version}</span>
                    <StatusBadge tone={obj.tone}>{obj.shortLabel}</StatusBadge>
                  </div>
                  {sigQ?.isPending ? <StatusBadge tone="neutral">计算中…</StatusBadge> : sig ? (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <StatusBadge tone={sig.complete ? 'pos' : 'neg'}>
                        {sig.complete ? <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" /> : <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />}
                        <span>{sig.complete ? '数据完整' : '数据缺失·暂停'}</span>
                      </StatusBadge>
                      {sig.stale && <StatusBadge tone="warn">数据滞后</StatusBadge>}
                    </div>
                  ) : null}
                </div>

                {sigQ?.isError && <div role="alert" className="rounded border border-rose-500/30 bg-rose-500/12 px-3 py-2 text-xs text-neg">实时信号读取失败：{sigQ.error instanceof Error ? sigQ.error.message : '未知错误'}</div>}

                {sig && !sig.complete && (
                  <div role="alert" className="flex flex-col gap-1.5 rounded-md border border-rose-500/35 bg-rose-500/12 px-3 py-2 text-xs text-neg">
                    <div className="flex items-center gap-1.5 font-semibold"><ShieldAlert className="h-4 w-4 shrink-0" aria-hidden="true" />数据缺失已暂停输出目标暴露（Fail-Closed，严禁沿用前值）</div>
                    {sig.missing_reasons.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {sig.missing_reasons.map((mr) => <StatusBadge key={mr.code} tone="neg" className="font-mono">{mr.code}: {mr.label}</StatusBadge>)}
                      </div>
                    )}
                  </div>
                )}

                {sig && (
                  <>
                    <div className="flex flex-col gap-2 rounded-md border border-border bg-surface p-3 tabular-nums">
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <div className="flex flex-wrap items-baseline gap-2.5">
                          <span className="text-xs text-secondary">组合目标暴露</span>
                          <span className="font-mono text-kpi font-semibold text-primary">{sig.complete && sig.sleeve_exposure != null ? fmtExp(sig.sleeve_exposure) : '—'}</span>
                          {sig.prev_sleeve_exposure != null && (
                            <span className="font-mono text-xs text-secondary">
                              前日 {fmtExp(sig.prev_sleeve_exposure)}
                              {deltaPp != null && Math.abs(deltaPp) >= 0.05 && <span className={cn('ml-1.5 font-medium', deltaPp > 0 ? 'text-pos' : 'text-neg')}>({deltaPp > 0 ? '+' : ''}{deltaPp.toFixed(1)}pp)</span>}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 font-mono text-xs text-muted">
                          <span>{sig.data_as_of ?? '—'} → {sig.signal_for_session ?? '—'}</span>
                          {sig.trial && <span className="inline-flex items-center gap-1 text-pos"><ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />#{sig.trial.trial_id}</span>}
                        </div>
                      </div>
                      <div className="relative h-2.5 w-full overflow-hidden rounded-full border border-border bg-canvas" title={sig.complete && sig.sleeve_exposure != null ? `目标暴露 ${fmtExp(sig.sleeve_exposure)}` : '数据缺失·暂停输出'}>
                        {!sig.complete || expPct == null ? (
                          <div className="h-full w-full opacity-85" style={DARK_HATCHED_NA_STYLE} />
                        ) : (
                          <div className={cn('h-full rounded-full transition-all', expPct >= 75 ? 'bg-emerald-400/80' : expPct > 0 ? 'bg-sky-400/80' : 'bg-slate-600')} style={{ width: `${expPct}%` }} />
                        )}
                        {prevPct != null && sig.complete && <div aria-hidden="true" className="absolute inset-y-0 w-[2px] -translate-x-1/2 bg-slate-200/85" style={{ left: `${prevPct}%` }} />}
                      </div>
                    </div>
                    {sig.legs.length > 0 && <DataTable columns={legColumns} rows={sig.legs} getRowKey={(l) => l.symbol} stickyHeader={false} className="rounded-md border border-border bg-surface" />}
                  </>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2 text-xs text-muted">
                  <span>{sig ? `${sig.return_basis_enum.label} · ${sig.fill_convention}` : '只读实时信号'}</span>
                  <button type="button" onClick={() => onInspectStrategy(strategy.key, strategy.version)} className="inline-flex items-center gap-1 font-medium text-info hover:underline">
                    <span>详情与历史回放</span><ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </Section>
  )
}
