import { Activity, ShieldCheck } from 'lucide-react'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import {
  fmtSigned,
  type ProductionSignalsV2,
  type StrategyRegistryItem,
} from './quantHelpers'

function p1Tone(state: string | undefined): StatusBadgeTone {
  if (state === 'red') return 'neg'
  if (state === 'caution') return 'warn'
  if (state === 'normal') return 'pos'
  return 'neutral'
}

export function SignalDesk({
  signals,
  promotedStrategies,
  isPending,
}: {
  signals: ProductionSignalsV2 | null | undefined
  promotedStrategies: readonly StrategyRegistryItem[]
  isPending: boolean
}) {
  const { openQuickFact } = useQuickFact()
  const descOnly = signals?.descriptive_only !== false
  const p1 = signals?.p1_tail_overlay
  const p2Items = signals?.p2_index_cta?.items ?? []
  const sectorCs = signals?.sector_cs_ranks
  const leaders = (sectorCs?.items ?? []).filter((it) => it.status === 'leader')
  const posture = signals?.posture

  return (
    <ModuleCard
      moduleId="quant:signal-desk"
      kind="quant_signal_desk"
      title="信号台"
      subtitle="已晋升实盘 · Tier A 领跑板块 · 描述性宏观/趋势体制"
      asOf={signals?.as_of ?? null}
      route="/quant"
      testId="quant-signal-desk"
      getContext={() => ({
        schema_version: signals?.schema_version ?? 'tb.production_signals/2',
        descriptive_only: descOnly,
        p1_state: p1?.state ?? 'unknown',
        promoted_count: promotedStrategies.length,
        top_sectors: sectorCs?.top_symbols?.join(',') ?? '',
      })}
      actions={
        <StatusBadge tone={descOnly ? 'info' : 'pos'}>
          {descOnly ? '候选未晋升 · 仅描述性体制' : '已过 v1.6 晋升'}
        </StatusBadge>
      }
      bodyClassName="space-y-4"
    >
      {isPending && !signals ? (
        <div className="py-6 text-center text-xs text-muted">正在加载信号台快照…</div>
      ) : (
        <>
          {/* 1. Promoted live strategies */}
          <div className="space-y-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-primary">
              <ShieldCheck className="h-3.5 w-3.5 text-pos" aria-hidden="true" />
              <span>已晋升实盘策略（strategy-proto-v1.6）</span>
              <StatusBadge tone={promotedStrategies.length > 0 ? 'pos' : 'neutral'}>
                {promotedStrategies.length}
              </StatusBadge>
            </div>
            {promotedStrategies.length === 0 ? (
              <div className="rounded-md border border-dashed border-border-strong bg-canvas/50 px-3 py-2.5 text-xs text-muted">
                暂无已通过 strategy-proto-v1.6 严格门禁晋升的实盘策略；当前仅展示客观市场体制标签，不输出未验证仓位百分比。
              </div>
            ) : (
              <div className="flex flex-wrap gap-2">
                {promotedStrategies.map((st) => (
                  <div
                    key={st.id}
                    className="flex items-center gap-2 rounded-md border border-pos/35 bg-pos/10 px-2.5 py-1.5 text-xs"
                  >
                    <span className="font-mono font-semibold text-primary">{st.key}</span>
                    <span className="text-secondary">v{st.version}</span>
                    <StatusBadge tone="pos">实盘</StatusBadge>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 2. Descriptive P1/P2 regime badges (NO unvalidated % exposure numbers) */}
          <div className="grid gap-3 md:grid-cols-2">
            <div className="rounded-md border border-border bg-canvas/60 p-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-secondary">P1 宏观四柱尾部体制</span>
                <StatusBadge tone={p1Tone(p1?.state)}>
                  {p1?.state_label ?? '数据不足'}
                </StatusBadge>
              </div>
              <p className="mt-1.5 text-xs text-muted">
                {p1
                  ? `${p1.stressed_pillar_count}/${p1.available_pillar_count} 支柱承压`
                  : '等待宏观压力输入'}
                {!descOnly && p1?.haircut != null ? ` · 风险系数 ${p1.haircut.toFixed(1)}×` : ''}
              </p>
              {posture?.label_zh && (
                <p className="mt-1 text-xs text-secondary">
                  综合体制：<strong className="font-medium text-primary">{posture.label_zh}</strong>
                </p>
              )}
            </div>

            <div className="rounded-md border border-border bg-canvas/60 p-3 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-secondary">P2 指数趋势票档（21/63/252D）</span>
                <Activity className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              </div>
              <div className="mt-1.5 flex flex-wrap gap-2">
                {p2Items.length === 0 ? (
                  <span className="text-muted">数据不足</span>
                ) : (
                  p2Items.map((it) => (
                    <div
                      key={it.symbol}
                      className="inline-flex items-center gap-1.5 rounded border border-border bg-surface px-2 py-1 font-mono text-xs"
                    >
                      <button
                        type="button"
                        onClick={() => openQuickFact(it.symbol)}
                        className="font-semibold text-info hover:underline"
                      >
                        {it.symbol}
                      </button>
                      <span className="text-secondary">
                        {it.votes_on != null ? `${it.votes_on}/${it.votes_total} 票` : '—'}
                      </span>
                      {!descOnly && it.effective_exposure != null && (
                        <span className="text-primary">
                          {Math.round(it.effective_exposure * 100)}%
                        </span>
                      )}
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>

          {/* 3. Tier A F1+F2 leading sector basket */}
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-primary">
                Tier A 领跑板块篮子（F1_MOM + F2_LOW_RISK）
              </span>
              <span className="font-mono text-xs text-muted">
                {sectorCs?.as_of ? `as_of ${sectorCs.as_of}` : '无截面快照'}
              </span>
            </div>
            {sectorCs?.status !== 'ok' || leaders.length === 0 ? (
              <div className="rounded-md border border-dashed border-border-strong bg-canvas/50 px-3 py-2 text-xs text-muted">
                {sectorCs?.summary_zh || 'Tier A cs_scores 尚无 F1_MOM + F2_LOW_RISK 板块快照。'}
              </div>
            ) : (
              <div className="grid gap-2 sm:grid-cols-3">
                {leaders.map((sec) => (
                  <button
                    key={sec.symbol}
                    type="button"
                    onClick={() => openQuickFact(sec.symbol)}
                    className="flex flex-col gap-1 rounded-md border border-border bg-canvas/70 px-3 py-2 text-left text-xs transition-colors hover:border-info/50 hover:bg-hover"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-info">{sec.symbol}</span>
                      <StatusBadge tone="pos">#{sec.rank ?? '—'}</StatusBadge>
                    </div>
                    <div className="flex items-center justify-between font-mono text-xs text-secondary tabular-nums">
                      <span>综合 z {fmtSigned(sec.combined_z, 2)}</span>
                      <span>
                        F1 {fmtSigned(sec.f1_mom_z, 1)} / F2 {fmtSigned(sec.f2_low_risk_z, 1)}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </ModuleCard>
  )
}
