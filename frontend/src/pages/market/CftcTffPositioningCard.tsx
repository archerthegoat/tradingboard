import type { CftcTffPanelModel, TffCohortStatsModel, TffContractSummaryModel } from '@/api/queries'
import { StatusBadge } from '@/components/Primitives'
import { TelemetryPlate } from '@/components/TelemetryPlate'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

const DEFAULT_NAAIM_NOTE =
  'naaim.org 未提供可直接抓取的结构化机器接口，当前采用 CFTC TFF 资产管理机构（Asset Manager）官方周报仓位作为机构参与度代理指标。'

const EXPLAINER_STEPS: readonly string[] = [
  'CFTC TFF（Traders in Financial Futures）为每周二持仓、周五公布的官方期货头寸报告，清晰拆分长线配置型「资产管理机构」与偏战术对冲的「杠杆资金」。',
  '净头寸占比（% OI）与 3 年滚动分位（Pxx）用于衡量仓位拥挤度；仅作客观持仓结构描述，不构成直接择时买卖信号。',
  '「多头占比」发丝进度条以 Long / (Long + Short) 计算并钳位至 0%–100%，直观对比多空两侧筹码倾斜。',
]

function fmtSignedInt(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  const rounded = Math.round(v)
  if (rounded === 0) return '0'
  return `${rounded > 0 ? '+' : ''}${rounded.toLocaleString('en-US')}`
}

function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  if (Math.abs(v) < 0.05) return `0.${'0'.repeat(digits)}%`
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function hasCohortData(cohort: TffCohortStatsModel | undefined): boolean {
  return Boolean(
    cohort &&
      (isNum(cohort.net) ||
        isNum(cohort.net_change_1w) ||
        isNum(cohort.net_pct_oi) ||
        isNum(cohort.long_ratio_pct) ||
        isNum(cohort.net_pct_3y)),
  )
}

function CohortBlock({ cohort }: { cohort: TffCohortStatsModel }) {
  const clampedLongPct = isNum(cohort.long_ratio_pct)
    ? Math.max(0, Math.min(100, cohort.long_ratio_pct))
    : null
  const barTone =
    cohort.cohort === 'asset_manager' ? 'bg-warn/75' : 'bg-info/75'
  const crowdTone =
    cohort.crowd === '多头拥挤' ? 'warn' : cohort.crowd === '空头拥挤' ? 'info' : 'neutral'
  const deltaCls = !isNum(cohort.net_change_1w)
    ? 'text-muted'
    : cohort.net_change_1w > 0
      ? 'text-pos'
      : cohort.net_change_1w < 0
        ? 'text-neg'
        : 'text-secondary'

  return (
    <div className="flex flex-col gap-2 rounded-md border border-white/[0.06] bg-canvas/55 px-3 py-2.5 tabular-nums">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs font-medium text-secondary">
          {cohort.label_zh || (cohort.cohort === 'asset_manager' ? '资产管理机构' : '杠杆资金')}
        </span>
        {cohort.crowd && <StatusBadge tone={crowdTone}>{cohort.crowd}</StatusBadge>}
      </div>

      <div className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
        <div className="flex items-baseline justify-between gap-1">
          <span className="text-muted">净仓位</span>
          <span className={cn('font-mono font-semibold', isNum(cohort.net) ? 'text-primary' : 'text-muted')}>
            {fmtSignedInt(cohort.net)}
          </span>
        </div>
        <div className="flex items-baseline justify-between gap-1">
          <span className="text-muted">1W Δ</span>
          <span className={cn('font-mono font-medium', deltaCls)}>
            {fmtSignedInt(cohort.net_change_1w)}
          </span>
        </div>
        <div className="flex items-baseline justify-between gap-1">
          <span className="text-muted">% OI</span>
          <span className={cn('font-mono', isNum(cohort.net_pct_oi) ? 'text-primary' : 'text-muted')}>
            {fmtSignedPct(cohort.net_pct_oi, 1)}
          </span>
        </div>
        <div className="flex items-baseline justify-between gap-1">
          <span className="text-muted">3Y 分位</span>
          <span className={cn('font-mono', isNum(cohort.net_pct_3y) ? 'text-secondary' : 'text-muted')}>
            {isNum(cohort.net_pct_3y) ? `P${Math.round(cohort.net_pct_3y)}` : '—'}
          </span>
        </div>
      </div>

      <div className="flex flex-col gap-1">
        <div className="flex items-center justify-between text-xs text-muted">
          <span>多头占比</span>
          <span className="font-mono text-secondary">
            {clampedLongPct != null ? `${clampedLongPct.toFixed(1)}%` : '—'}
          </span>
        </div>
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
          {clampedLongPct != null && (
            <div
              className={cn('h-full rounded-full transition-all', barTone)}
              style={{ width: `${clampedLongPct.toFixed(1)}%` }}
            />
          )}
        </div>
      </div>
    </div>
  )
}

function ContractCard({ contract }: { contract: TffContractSummaryModel }) {
  return (
    <article
      data-testid={`cftc-tff-contract-${contract.symbol}`}
      className="flex flex-col gap-3 rounded-lg border border-white/[0.07] bg-[#08080A]/50 p-3.5"
    >
      <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-white/[0.06] pb-2">
        <div className="flex items-baseline gap-2">
          <span className="font-mono text-table font-semibold text-primary">{contract.symbol}</span>
          <span className="text-xs text-secondary">{contract.label}</span>
        </div>
        <span className="font-mono text-xs text-muted tabular-nums">{contract.as_of ?? '—'}</span>
      </header>

      <div className="flex flex-col gap-2.5">
        <CohortBlock cohort={contract.asset_manager} />
        <CohortBlock cohort={contract.leveraged_money} />
      </div>

      {contract.divergence_note_zh && (
        <p className="border-t border-white/[0.06] pt-2 text-xs leading-relaxed text-secondary">
          {contract.divergence_note_zh}
        </p>
      )}
    </article>
  )
}

export function CftcTffPositioningCard({ cftcTff }: { cftcTff?: CftcTffPanelModel | null }) {
  const contracts = cftcTff?.contracts ?? []
  const hasAnyData = contracts.some(
    (c) => hasCohortData(c.asset_manager) || hasCohortData(c.leveraged_money),
  )
  const naaimNote = cftcTff?.naaim_note?.trim() || DEFAULT_NAAIM_NOTE
  const subtitle = cftcTff?.as_of ? `截至 ${cftcTff.as_of}` : '暂未同步'

  return (
    <div data-testid="cftc-tff-positioning-card">
      <TelemetryPlate
        title="CFTC TFF 机构与杠杆资金仓位"
        ariaLabel="CFTC TFF 机构与杠杆资金仓位"
        subtitle={subtitle}
        explainerTitle="CFTC TFF 机构与杠杆资金仓位 · 怎么看"
        explainerSteps={EXPLAINER_STEPS}
      >
        <div className="flex flex-col gap-4">
          {hasAnyData ? (
            <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
              {contracts.map((contract) => (
                <ContractCard key={contract.symbol} contract={contract} />
              ))}
            </div>
          ) : (
            <div className="rounded-lg border border-white/[0.07] bg-[#08080A]/50 px-4 py-6 text-center text-xs text-muted">
              暂无 CFTC TFF 期货持仓数据，待周度报告同步后自动展示。
            </div>
          )}

          <footer className="flex flex-col gap-1 rounded-md border border-white/[0.06] bg-canvas/55 px-3.5 py-2.5 text-xs leading-relaxed text-muted">
            {cftcTff?.note && <p>{cftcTff.note}</p>}
            <p className="text-secondary">{naaimNote}</p>
          </footer>
        </div>
      </TelemetryPlate>
    </div>
  )
}
