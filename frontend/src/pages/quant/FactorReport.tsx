import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { cn } from '@/lib/utils'
import {
  type CsFactorEvalItem,
  type FactorTier,
  factorLabel,
  fmtNum,
  fmtPct,
  fmtPctSigned,
  fmtSigned,
  quantFactorsQuery,
} from './quantHelpers'

function verdictMeta(item: CsFactorEvalItem): { label: string; tone: StatusBadgeTone } {
  if (item.tier === 'B' && item.verdict === 'diagnostic_pass') {
    return { label: '诊断通过', tone: 'info' }
  }
  if (item.verdict === 'promoted') return { label: '通过晋升', tone: 'pos' }
  if (item.verdict === 'diagnostic_pass') return { label: '诊断通过', tone: 'info' }
  if (item.verdict === 'insufficient_data') return { label: '样本不足', tone: 'neutral' }
  return { label: '未通过', tone: 'neg' }
}

export function FactorReport() {
  const [tierFilter, setTierFilter] = useState<'all' | FactorTier>('all')
  const factorsQ = useQuery(quantFactorsQuery(tierFilter === 'all' ? undefined : tierFilter))
  const items = factorsQ.data?.items ?? []

  return (
    <ModuleCard
      moduleId="quant:factor-report"
      kind="quant_factor_report"
      title="因子报告"
      subtitle="factor-proto-v1 记分卡（Dev 截断评估；Tier B 仅作诊断，不可晋升）"
      route="/quant"
      testId="quant-factor-report"
      getContext={() => ({
        protocol: factorsQ.data?.protocol ?? 'factor-proto-v1',
        tier_filter: tierFilter,
        count: items.length,
      })}
      actions={
        <div className="flex items-center gap-1 text-xs" role="group" aria-label="因子层级筛选">
          {(['all', 'A', 'B'] as const).map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setTierFilter(k)}
              className={cn(
                'h-6 rounded border px-2 transition-colors',
                tierFilter === k
                  ? 'border-info/50 bg-info/10 font-medium text-info'
                  : 'border-border bg-canvas text-secondary hover:bg-hover',
              )}
            >
              {k === 'all' ? '全部' : `Tier ${k}`}
            </button>
          ))}
        </div>
      }
      bodyClassName="space-y-2"
    >
      {factorsQ.isPending ? (
        <div className="py-6 text-center text-xs text-muted">正在加载因子评估表…</div>
      ) : factorsQ.isError ? (
        <div className="rounded-md border border-neg/30 bg-neg/10 px-3 py-2 text-xs text-neg">
          因子评估表读取失败：{factorsQ.error instanceof Error ? factorsQ.error.message : '未知错误'}
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-md border border-dashed border-border-strong px-4 py-6 text-center text-xs text-muted">
          暂无 `factor-proto-v1` 评估记录（请先运行 `tb quant compute`）。
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full border-collapse text-left text-xs tabular-nums">
            <thead className="bg-canvas text-xs font-medium text-muted">
              <tr className="border-b border-border">
                <th className="px-3 py-2">因子</th>
                <th className="px-2 py-2">池</th>
                <th className="px-2 py-2 text-right">RankIC</th>
                <th className="px-2 py-2 text-right">IC-IR</th>
                <th className="px-2 py-2 text-right">HAC-t</th>
                <th className="px-2 py-2 text-right">单调性 ρ</th>
                <th className="px-2 py-2 text-right">Net Q5-Q1</th>
                <th className="px-2 py-2 text-right">换手</th>
                <th className="px-2 py-2 text-right">Decay63</th>
                <th className="px-2 py-2">denom_basis</th>
                <th className="px-3 py-2 text-right">结论</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/70">
              {items.map((it) => {
                const vm = verdictMeta(it)
                return (
                  <tr key={`${it.tier}-${it.factor_id}`} className="hover:bg-hover/50">
                    <td className="px-3 py-1.5">
                      <div className="font-mono font-semibold text-primary">{it.factor_id}</div>
                      <div className="text-xs text-muted">{factorLabel(it.factor_id)}</div>
                    </td>
                    <td className="px-2 py-1.5">
                      <StatusBadge tone={it.tier === 'A' ? 'pos' : 'warn'}>
                        {it.tier}
                      </StatusBadge>
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-primary">
                      {fmtSigned(it.ic_mean, 3)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-secondary">
                      {fmtSigned(it.ic_ir, 2)}
                    </td>
                    <td
                      className={cn(
                        'px-2 py-1.5 text-right font-mono',
                        Math.abs(it.ic_hac_t ?? 0) >= 2 ? 'font-semibold text-primary' : 'text-secondary',
                      )}
                    >
                      {fmtSigned(it.ic_hac_t, 2)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-secondary">
                      {fmtNum(it.mono_rho, 2)}
                    </td>
                    <td
                      className={cn(
                        'px-2 py-1.5 text-right font-mono font-medium',
                        (it.qspread_net_ann ?? 0) > 0
                          ? 'text-pos'
                          : (it.qspread_net_ann ?? 0) < 0
                            ? 'text-neg'
                            : 'text-secondary',
                      )}
                    >
                      {fmtPctSigned(it.qspread_net_ann, 1)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-secondary">
                      {fmtPct(it.turnover, 1)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-secondary">
                      {fmtSigned(it.decay63, 3)}
                    </td>
                    <td className="px-2 py-1.5 font-mono text-xs text-muted">
                      {it.denom_basis ?? '—'}
                    </td>
                    <td className="px-3 py-1.5 text-right">
                      <StatusBadge tone={vm.tone}>{vm.label}</StatusBadge>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </ModuleCard>
  )
}
