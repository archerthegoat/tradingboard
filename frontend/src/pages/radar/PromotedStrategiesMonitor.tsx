import { useQueries } from '@tanstack/react-query'
import { ArrowRight, Compass, Lock, Radio, ShieldAlert } from 'lucide-react'
import { Link } from 'react-router'
import {
  PILLAR_STATE_STYLE,
  type PillarRiskState,
  type StrategyRecordModel,
  type TargetExposureSignalResponse,
  strategySignalQuery,
  strategyTearsheetQuery,
} from '@/api/queries'
import { Section, StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { type RecentSignalTrace, SignalPulseChart } from './SignalPulseChart'

export type RadarPillarSummary = {
  key: string
  title: string
  state: PillarRiskState
  stateLabel: string
}

const STATE_PROXIMITY_PCT: Record<PillarRiskState, number> = {
  normal: 26,
  alert: 64,
  high: 94,
  unknown: 12,
}

export function PromotedStrategiesMonitor({
  promotedStrategies,
  candidateCount = 0,
  pillars = [],
  signalsById,
  recentSignalTraces,
  isPending,
  isError,
  errorMessage,
  chainValid,
  chainErrors,
  onInspectStrategy,
  onOpenStrategiesLab,
}: {
  promotedStrategies: StrategyRecordModel[]
  candidateCount?: number
  pillars?: readonly RadarPillarSummary[]
  signalsById?: Record<number, TargetExposureSignalResponse>
  recentSignalTraces?: Record<number, RecentSignalTrace>
  isPending: boolean
  isError: boolean
  errorMessage?: string
  chainValid?: boolean
  chainErrors?: string[]
  onInspectStrategy: (key: string, version: number) => void
  onOpenStrategiesLab: () => void
}) {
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

  return (
    <Section
      ariaLabel="已晋升策略实时暴露监控"
      title={
        <span className="inline-flex items-center gap-2">
          <Radio className="h-4 w-4 text-info" aria-hidden="true" />
          <span>已晋升策略实时信号</span>
        </span>
      }
      subtitle={`已晋升生效 ${promotedStrategies.length} 项`}
      actions={
        <button
          type="button"
          onClick={onOpenStrategiesLab}
          className="inline-flex items-center gap-1 whitespace-nowrap text-xs font-medium text-info hover:underline"
        >
          <span>策略验证实验室</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      }
      divided={false}
    >
      {chainValid === false && (
        <div role="alert" className="flex flex-col gap-1 rounded-lg border border-rose-500/30 bg-rose-500/12 px-3.5 py-2.5 text-xs text-neg">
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
        <div role="alert" className="rounded-lg border border-rose-500/30 bg-rose-500/12 px-3.5 py-3 text-table text-neg">
          策略实时信号读取失败：{errorMessage ?? '请检查本地服务'}
        </div>
      ) : isPending ? (
        <div role="status" aria-busy="true" className="tb-glass h-56 animate-pulse rounded-xl p-4" />
      ) : promotedStrategies.length === 0 ? (
        <div
          aria-label="四柱风险接近度与策略管线"
          className="tb-glass flex flex-col gap-4 rounded-xl p-5 text-table"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Compass className="h-4 w-4 text-info" aria-hidden="true" />
              <span className="font-semibold text-primary">四柱风险接近度与策略检验进度</span>
            </div>
            <StatusBadge tone="neutral">
              <Lock className="h-3.5 w-3.5" aria-hidden="true" />
              <span>已晋升 0 · 研究队列 {candidateCount}</span>
            </StatusBadge>
          </div>

          {pillars.length > 0 && (
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {pillars.map((p) => {
                const st = PILLAR_STATE_STYLE[p.state] ?? PILLAR_STATE_STYLE.unknown
                const widthPct = STATE_PROXIMITY_PCT[p.state] ?? 12
                return (
                  <div key={p.key} className="flex flex-col gap-1.5 rounded-lg border border-border bg-canvas/80 p-3 text-xs tabular-nums">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-primary">{p.title}</span>
                      <span className={cn('font-medium', st.text)}>{p.stateLabel}</span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-surface">
                      <div className={cn('h-full rounded-full transition-all', st.bar)} style={{ width: `${widthPct}%` }} />
                    </div>
                  </div>
                )
              })}
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3 text-xs text-secondary">
            <span>仅通过样本内稳健性、压力测试与样本外验收的策略会展示实时仓位信号</span>
            <Link to="/quant?tab=strategies" className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline">
              <span>查看策略验证</span>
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
                signalError={!bffSignal && sigQ?.isError ? (sigQ.error instanceof Error ? sigQ.error.message : '未知错误') : null}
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
