import type {
  MacroStressMetricModel,
  MacroStressModel,
  MacroStressPillarKey,
  MacroStressPillarModel,
  MacroStressState,
} from '@/api/queries'
import { DraggableContextBlock, ModuleCard } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

const STRESS_THRESHOLD = 70

const STATE_META: Record<MacroStressState, { label: string; tone: StatusBadgeTone; barCls: string }> = {
  normal: { label: '常态', tone: 'pos', barCls: 'bg-pos/75' },
  caution: { label: '警戒', tone: 'warn', barCls: 'bg-warn/80' },
  high: { label: '高压', tone: 'neg', barCls: 'bg-neg/80' },
  stressed: { label: '承压', tone: 'neg', barCls: 'bg-neg/80' },
  unknown: { label: '数据不足', tone: 'neutral', barCls: 'bg-slate-300' },
}

const DEFAULT_PILLARS: readonly { key: MacroStressPillarKey; title: string; metricLabels: readonly [string, string] }[] = [
  { key: 'trend_breadth', title: '趋势与广度', metricLabels: ['SPX 相对 200DMA', 'SP500 > 50DMA 广度'] },
  { key: 'vol_tail', title: '波动与尾部', metricLabels: ['VIX 隐含波动', 'VIX ÷ VIX3M 期限比'] },
  { key: 'credit_funding', title: '信用与资金', metricLabels: ['信用利差', 'SOFR − IORB 5D 中位'] },
  { key: 'rates_carry', title: '利率与套息', metricLabels: ['10Y 实际利率 63D 变动', '2s10s 收益率曲线'] },
]

function formatMetricRaw(metric: MacroStressMetricModel): string {
  if (!isNum(metric.raw_value)) return '—'
  const v = metric.raw_value
  const unit = (metric.unit ?? '').trim()
  if (unit === '%') return `${v.toFixed(2)}%`
  if (unit === 'bp') return `${v > 0 ? '+' : ''}${v.toFixed(1)} bp`
  if (unit === 'pp') return `${v > 0 ? '+' : ''}${v.toFixed(2)} pp`
  if (unit === 'x' || unit === '×') return `${v.toFixed(3)}×`
  return `${v.toFixed(2)}${unit ? ` ${unit}` : ''}`
}

function MetricPercentileBar({ metric }: { metric: MacroStressMetricModel }) {
  const isDisplayOnly = Boolean(metric.display_only)
  const isGatedBenign = Boolean(metric.gated_benign)
  const isSuppressed = isDisplayOnly || isGatedBenign
  const hasPct = !isSuppressed && isNum(metric.percentile) && !metric.stale
  const pct = hasPct ? Math.max(0, Math.min(100, metric.percentile!)) : 0
  const isStressed = hasPct && pct >= STRESS_THRESHOLD
  const isCaution = hasPct && pct >= 55 && pct < STRESS_THRESHOLD
  const fillCls = isStressed ? 'bg-neg/80' : isCaution ? 'bg-warn/80' : 'bg-info/75'

  return (
    <div
      data-testid={`macro-stress-metric-${metric.key}`}
      data-stale={metric.stale ? 'true' : 'false'}
      data-display-only={isDisplayOnly ? 'true' : 'false'}
      data-gated-benign={isGatedBenign ? 'true' : 'false'}
      className="flex flex-col gap-1 text-xs tabular-nums"
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 truncate text-secondary" title={metric.source_key ? `${metric.label} · ${metric.source_key}` : metric.label}>
          {metric.label}
          {metric.inverted && <span className="ml-1 text-muted">(反向)</span>}
        </span>
        <div className="flex shrink-0 items-baseline gap-2 font-mono">
          <span className={cn(metric.stale || !isNum(metric.raw_value) ? 'text-muted' : 'text-primary font-medium')}>
            {formatMetricRaw(metric)}
          </span>
          {isDisplayOnly ? (
            <span className="rounded border border-border bg-elevated px-1.5 py-0 font-sans text-xs font-medium text-muted">
              仅展示
            </span>
          ) : isGatedBenign ? (
            <span className="rounded border border-pos/25 bg-pos/[0.08] px-1.5 py-0 font-sans text-xs font-medium text-pos">
              平稳(&lt;10bp)
            </span>
          ) : (
            <span
              className={cn(
                'min-w-[38px] text-right font-semibold',
                !hasPct ? 'text-muted' : isStressed ? 'text-neg' : isCaution ? 'text-warn' : 'text-secondary',
              )}
            >
              {metric.stale ? '滞后' : hasPct ? `P${Math.round(pct)}` : '暂缺'}
            </span>
          )}
        </div>
      </div>

      {!isSuppressed && (
        <div
          role="progressbar"
          aria-label={`${metric.label} 因果分位`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={hasPct ? Math.round(pct) : undefined}
          className={cn(
            'relative h-2 w-full overflow-hidden rounded-full',
            hasPct ? 'bg-elevated ring-1 ring-border' : 'border border-dashed border-border-strong bg-elevated/50',
          )}
        >
          <span
            aria-hidden="true"
            style={{ left: `${STRESS_THRESHOLD}%` }}
            className="absolute inset-y-0 z-10 w-px bg-slate-500/55"
            title="70% 压力阈值线"
          />
          {hasPct && (
            <span
              style={{ width: `${Math.max(2, pct).toFixed(1)}%` }}
              className={cn('block h-full rounded-full transition-[width] duration-300', fillCls)}
            />
          )}
        </div>
      )}

      {metric.obs_date && (
        <div className="flex items-center justify-between gap-2 font-mono text-xs text-muted">
          <span>{metric.obs_date}</span>
          {isNum(metric.n_obs) && <span>n={metric.n_obs}</span>}
        </div>
      )}
    </div>
  )
}

function buildFallbackPillars(): MacroStressPillarModel[] {
  return DEFAULT_PILLARS.map((def) => ({
    key: def.key,
    title: def.title,
    score: null,
    stressed: false,
    state: 'unknown',
    state_label: '数据不足',
    available_metrics: 0,
    metrics: def.metricLabels.map((label, idx) => ({
      key: `${def.key}_${idx}`,
      label,
      raw_value: null,
      percentile: null,
      stale: false,
    })),
  }))
}

export function MacroStressPanel({
  macroStress,
  asOf,
}: {
  macroStress?: MacroStressModel | null
  asOf?: string | null
}) {
  const effectiveAsOf = macroStress?.as_of ?? asOf ?? null
  const overallState: MacroStressState = macroStress?.state ?? 'unknown'
  const stateMeta = STATE_META[overallState] ?? STATE_META.unknown
  const stressedCount = macroStress?.stressed_pillar_count ?? 0
  const availableCount = macroStress?.available_pillar_count ?? 0
  const calmStreak = macroStress?.calm_streak ?? 0
  const exitRequired = Math.max(1, macroStress?.exit_required_days ?? 2)
  const hysteresisActive = Boolean(macroStress?.hysteresis_active)
  const pillars = macroStress?.pillars?.length ? macroStress.pillars : buildFallbackPillars()

  const headline = macroStress?.state_label?.trim() || stateMeta.label
  const summaryText =
    macroStress?.summary_zh?.trim() ||
    (macroStress
      ? '四柱因果扩张分位监控，单柱 ≥ P70 计入承压柱；需连续 2 日 ≤1 柱回落常态。'
      : '等待后端宏观压力四柱序列同步（缺失指标诚实留白，绝不补零）。')

  const hysteresisLabel = hysteresisActive
    ? `滞回锁定 · 解除进度 ${Math.min(calmStreak, exitRequired)}/${exitRequired} 日`
    : overallState === 'normal'
      ? `常态稳定 · ${Math.min(calmStreak, exitRequired)}/${exitRequired} 日`
      : `退出需连 ${exitRequired} 日 ≤1 柱`

  return (
    <ModuleCard
      moduleId="market:macro-stress"
      kind="macro_stress"
      title="宏观四柱因果压力面板"
      subtitle={`截至 ${effectiveAsOf ?? '—'} · 阈值 P70 · 零前瞻`}
      asOf={effectiveAsOf}
      route="/market"
      testId="macro-stress-panel"
      getContext={() => ({
        state: headline,
        stressed_pillars: `${stressedCount}/4`,
        available_pillars: availableCount,
        hysteresis_active: hysteresisActive,
        calm_streak: calmStreak,
        exit_required_days: exitRequired,
      })}
      actions={
        <div className="flex flex-wrap items-center gap-2 text-xs tabular-nums">
          <StatusBadge tone={stateMeta.tone}>{headline}</StatusBadge>
          <span
            data-testid="macro-stress-count"
            className="rounded-full border border-border bg-elevated px-2.5 py-0.5 font-mono font-semibold text-primary"
          >
            承压 {stressedCount}/{availableCount > 0 ? availableCount : 4}
          </span>
          <span
            data-testid="macro-stress-hysteresis"
            data-hysteresis-active={hysteresisActive ? 'true' : 'false'}
            className={cn(
              'rounded-full border px-2.5 py-0.5 font-mono',
              hysteresisActive
                ? 'border-warn/35 bg-warn/10 text-warn font-medium'
                : 'border-border bg-surface text-secondary',
            )}
          >
            {hysteresisLabel}
          </span>
        </div>
      }
    >
      <div className="flex flex-col gap-4">
        <p className="text-xs leading-relaxed text-secondary">{summaryText}</p>

        <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2">
          {pillars.map((pillar) => {
            const pMeta = STATE_META[pillar.state] ?? STATE_META.unknown
            const pScore = isNum(pillar.score) ? pillar.score : null
            return (
              <DraggableContextBlock
                key={pillar.key}
                moduleId={`market:macro-stress:${pillar.key}`}
                kind="macro_stress_pillar"
                title={`宏观压力 · ${pillar.title}`}
                asOf={effectiveAsOf}
                route="/market"
                compact
                testId={`macro-stress-pillar-${pillar.key}`}
                getContext={() => {
                  const ctx: Record<string, string | number | boolean | null> = {
                    pillar: pillar.title,
                    score: pScore != null ? Number(pScore.toFixed(1)) : null,
                    stressed: pillar.stressed,
                    state: pillar.state_label ?? pMeta.label,
                  }
                  for (const m of pillar.metrics ?? []) {
                    ctx[m.key] = isNum(m.percentile) ? Math.round(m.percentile) : null
                  }
                  return ctx
                }}
              >
                <div
                  className={cn(
                    'tb-porcelain flex h-full flex-col gap-3 p-4 tabular-nums',
                    pillar.stressed && '!border-l-[3px] !border-l-neg',
                    !pillar.stressed && pillar.state === 'caution' && '!border-l-[3px] !border-l-warn',
                  )}
                >
                  <header className="flex items-center justify-between gap-2 border-b border-border pb-2">
                    <div className="flex items-center gap-2">
                      <h3 className="text-sm font-semibold text-primary">{pillar.title}</h3>
                      <StatusBadge tone={pillar.stressed ? 'neg' : pMeta.tone}>
                        {pillar.stressed ? '承压' : (pillar.state_label ?? pMeta.label)}
                      </StatusBadge>
                    </div>
                    <span className="font-mono text-sm font-semibold text-primary">
                      {pScore != null ? `${pScore.toFixed(0)}` : '—'}
                      <span className="ml-0.5 text-xs font-normal text-muted">/100</span>
                    </span>
                  </header>

                  <div className="flex flex-col gap-3">
                    {(pillar.metrics ?? []).map((metric) => (
                      <MetricPercentileBar key={metric.key} metric={metric} />
                    ))}
                  </div>
                </div>
              </DraggableContextBlock>
            )
          })}
        </div>

        <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-2.5 text-xs text-muted">
          <span>四柱因果扩张分位（严格 ≤ 观测日，信用以长历史 BAA10Y 计分、HY OAS 仅展示、SOFR−IORB &lt;10bp 视作平稳，样本 &lt;60 日或滞后 &gt;10 日不计分）</span>
          <span className="font-mono">版本 {macroStress?.version ?? 'v1'}</span>
        </footer>
      </div>
    </ModuleCard>
  )
}
