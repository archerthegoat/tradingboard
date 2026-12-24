import { useQuery } from '@tanstack/react-query'
import {
  Activity,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Circle,
  Layers,
  Library,
} from 'lucide-react'
import { useState } from 'react'
import { combinerPresetQuery } from '@/api/queries'
import { StatusBadge } from '@/components/Primitives'
import { cn } from '@/lib/utils'

const WEIGHTING_LABELS: Record<string, string> = {
  equal_weight: '等权重',
  inverse_vol: '逆波动',
  inv_vol: '逆波动',
  erc: '等风险贡献',
}

const REBALANCE_LABELS: Record<string, string> = {
  monthly: '月频',
  weekly: '周频',
  daily: '日频',
}

function formatPresetSummary(preset: {
  strategy_ids?: number[]
  weighting?: string
  rebalance?: string
} | null | undefined): string | null {
  if (!preset || !Array.isArray(preset.strategy_ids) || preset.strategy_ids.length < 2) {
    return null
  }
  const w = WEIGHTING_LABELS[preset.weighting ?? ''] ?? preset.weighting ?? '等权重'
  const r = REBALANCE_LABELS[preset.rebalance ?? ''] ?? preset.rebalance ?? '月频'
  return `${preset.strategy_ids.length} 条 · ${w} / ${r}`
}

/**
 * Compact 3-Step Live Activation Header for `/quant`:
 * - Pure read-only Core queries (`combinerPresetQuery('radar_default')` — ZERO Sidecar calls on mount!).
 * - Automatically collapses once 3/3 steps are active (user can expand/collapse freely).
 * - Outer shell `.tb-plate`, inner step wells `.tb-porcelain` (zero nested backdrop-filter).
 */
export function QuantActivationHeader({
  strategyGroupsCount,
  strategiesLoaded,
  eventsCount,
  activeEventsCount,
  eventsLoaded,
  onJumpToStrategiesLibrary,
  onAutoCombine,
  onJumpToEventTemplates,
}: {
  strategyGroupsCount: number
  strategiesLoaded: boolean
  eventsCount: number
  activeEventsCount: number
  eventsLoaded: boolean
  onJumpToStrategiesLibrary: () => void
  onAutoCombine: () => void
  onJumpToEventTemplates: () => void
}) {
  const presetQuery = useQuery(combinerPresetQuery('radar_default'))
  const presetSummary = formatPresetSummary(presetQuery.data?.configured ? presetQuery.data.preset : null)

  const step1Done = strategiesLoaded && strategyGroupsCount > 0
  const step2Done = presetSummary !== null
  const step3Done = eventsLoaded && activeEventsCount > 0
  const completedCount = Number(step1Done) + Number(step2Done) + Number(step3Done)
  const allComplete = completedCount === 3

  const [manualOpen, setManualOpen] = useState<boolean | null>(null)
  const isExpanded = manualOpen !== null ? manualOpen : !allComplete

  const steps = [
    {
      id: 'strategies',
      index: 1,
      title: '回测策略库',
      done: step1Done,
      statusText: strategiesLoaded
        ? step1Done
          ? `${strategyGroupsCount} 就绪`
          : '待回测'
        : '按需加载',
      hint: '勾选 2–5 条策略启动组合试算',
      cta: '打开策略库',
      icon: Library,
      onClick: onJumpToStrategiesLibrary,
    },
    {
      id: 'combiner',
      index: 2,
      title: '组合试算 & 钉选到今日决策',
      done: step2Done,
      statusText: presetSummary ?? (presetQuery.isPending ? '读取预设…' : '未钉选'),
      hint: step2Done ? '已同步至今日决策组合卡' : '一键勾选前 2–3 条策略打开试算卡',
      cta: '一键组合试算',
      icon: Layers,
      onClick: onAutoCombine,
    },
    {
      id: 'events',
      index: 3,
      title: '风险预警 Pattern 模板试验',
      done: step3Done,
      statusText: eventsLoaded
        ? activeEventsCount > 0
          ? `已上线 ${activeEventsCount}`
          : eventsCount > 0
            ? `已建 ${eventsCount} · 待上线`
            : '0 预警模板'
        : '点击体验模板',
      hint: 'Dev-only · 非交易执行 · 写入不可篡改账本',
      cta: '体验预警模板',
      icon: Activity,
      onClick: onJumpToEventTemplates,
    },
  ] as const

  return (
    <section
      aria-label="量化验证三步激活引导"
      data-testid="quant-activation-header"
      className="tb-plate flex flex-col gap-3 px-4 py-3 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-semibold text-primary">三步激活量化验证台</span>
          <StatusBadge tone={allComplete ? 'pos' : 'info'}>
            <span className="font-mono tabular-nums">{completedCount}/3</span>
            <span>{allComplete ? '全部就绪' : '进行中'}</span>
          </StatusBadge>
          <StatusBadge tone="neutral">Dev-only · 零 OOS 解封</StatusBadge>
        </div>

        <button
          type="button"
          aria-expanded={isExpanded}
          data-testid="quant-activation-toggle"
          onClick={() => setManualOpen(!isExpanded)}
          className="inline-flex h-7 items-center gap-1 rounded-md border border-border bg-elevated px-2.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
        >
          <span>{isExpanded ? '收起' : '展开引导'}</span>
          {isExpanded ? (
            <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
          )}
        </button>
      </div>

      {isExpanded && (
        <div className="grid gap-2.5 md:grid-cols-3">
          {steps.map((step) => {
            const Icon = step.icon
            return (
              <div
                key={step.id}
                data-testid={`quant-activation-step-${step.id}`}
                data-done={step.done ? 'true' : 'false'}
                className={cn(
                  'tb-porcelain flex flex-col justify-between gap-2.5 p-3.5 transition-colors',
                  step.done && 'border-pos/30',
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    {step.done ? (
                      <CheckCircle2 className="h-4 w-4 shrink-0 text-pos" aria-hidden="true" />
                    ) : (
                      <Circle className="h-4 w-4 shrink-0 text-muted" aria-hidden="true" />
                    )}
                    <span className="font-semibold text-primary">
                      {step.index}. {step.title}
                    </span>
                  </div>
                  <StatusBadge tone={step.done ? 'pos' : 'neutral'} className="px-1.5 py-0">
                    {step.statusText}
                  </StatusBadge>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <span className="min-w-0 text-xs text-muted">{step.hint}</span>
                  <button
                    type="button"
                    data-testid={`quant-activation-cta-${step.id}`}
                    onClick={step.onClick}
                    className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-border-strong bg-elevated px-2.5 text-xs font-medium text-primary transition-colors hover:border-info/45 hover:bg-hover hover:text-info"
                  >
                    <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{step.cta}</span>
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      )}
    </section>
  )
}
