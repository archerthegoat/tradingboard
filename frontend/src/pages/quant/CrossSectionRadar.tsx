import { useQuery } from '@tanstack/react-query'
import { ArrowUpDown } from 'lucide-react'
import { useMemo, useState } from 'react'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  type FactorId,
  type FactorTier,
  factorLabel,
  fmtNum,
  fmtPct,
  fmtSigned,
  quantCrossSectionQuery,
  TIER_A_FACTORS,
  TIER_B_FACTORS,
} from './quantHelpers'

type SortKey = 'z' | 'rank_pct' | 'decile' | 'symbol'

export function CrossSectionRadar() {
  const { openQuickFact } = useQuickFact()
  const [tier, setTier] = useState<FactorTier>('A')
  const [factor, setFactor] = useState<FactorId>('composite')
  const [sortKey, setSortKey] = useState<SortKey>('z')
  const [sortAsc, setSortAsc] = useState(false)

  const allowedFactors = tier === 'A' ? TIER_A_FACTORS : TIER_B_FACTORS
  const activeFactor: FactorId = allowedFactors.includes(factor) ? factor : 'composite'
  const csQ = useQuery(quantCrossSectionQuery(tier, activeFactor))

  const rows = useMemo(() => {
    const list = [...(csQ.data?.rows ?? [])]
    list.sort((a, b) => {
      const dir = sortAsc ? 1 : -1
      if (sortKey === 'symbol') return dir * a.symbol.localeCompare(b.symbol)
      if (sortKey === 'decile') return dir * ((a.decile ?? -999) - (b.decile ?? -999))
      if (sortKey === 'rank_pct') return dir * ((a.rank_pct ?? -999) - (b.rank_pct ?? -999))
      return dir * ((a.z_sector_neutral ?? -999) - (b.z_sector_neutral ?? -999))
    })
    return list
  }, [csQ.data?.rows, sortAsc, sortKey])

  function toggleSort(key: SortKey) {
    if (sortKey === key) setSortAsc((v) => !v)
    else {
      setSortKey(key)
      setSortAsc(key === 'symbol')
    }
  }

  return (
    <ModuleCard
      moduleId="quant:cross-section-radar"
      kind="quant_cross_section"
      title="截面雷达"
      subtitle="行业中性 z 分数 · 实时排名与十分位（点击行打开标的速览）"
      asOf={csQ.data?.as_of ?? null}
      route="/quant"
      testId="quant-cross-section-radar"
      getContext={() => ({
        tier,
        factor: activeFactor,
        survivorship_status: csQ.data?.survivorship_status ?? 'unknown',
        count: csQ.data?.count ?? 0,
      })}
      actions={
        <StatusBadge tone={tier === 'A' ? 'pos' : 'warn'}>
          {tier === 'A' ? 'clean · 可晋升' : 'live_rank_only · 未校退市偏差'}
        </StatusBadge>
      }
      bodyClassName="space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-1.5" role="group" aria-label="资产池层级">
          {(['A', 'B'] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => {
                setTier(t)
                if (t === 'A' && !TIER_A_FACTORS.includes(factor)) setFactor('composite')
              }}
              className={cn(
                'h-7 rounded-md border px-2.5 font-medium transition-colors',
                tier === t
                  ? 'border-info/50 bg-info/10 text-info'
                  : 'border-border bg-canvas text-secondary hover:bg-hover',
              )}
            >
              {t === 'A' ? 'Tier A（ETF）' : 'Tier B（个股 + 12 篮子）'}
            </button>
          ))}
        </div>

        <select
          aria-label="截面因子选择"
          value={activeFactor}
          onChange={(e) => setFactor(e.target.value as FactorId)}
          className="h-7 rounded-md border border-border-strong bg-canvas px-2 text-xs text-primary"
        >
          {allowedFactors.map((fid) => (
            <option key={fid} value={fid}>
              {factorLabel(fid)} ({fid})
            </option>
          ))}
        </select>
      </div>

      {csQ.isPending ? (
        <div className="py-6 text-center text-xs text-muted">正在加载截面排名…</div>
      ) : csQ.isError ? (
        <div className="rounded-md border border-neg/30 bg-neg/10 px-3 py-2 text-xs text-neg">
          截面排名加载失败：{csQ.error instanceof Error ? csQ.error.message : '未知错误'}
        </div>
      ) : rows.length === 0 ? (
        <div className="rounded-md border border-dashed border-border-strong px-4 py-6 text-center text-xs text-muted">
          当前 Tier {tier} · {activeFactor} 暂无截面得分快照（需先运行截面因子计算）。
        </div>
      ) : (
        <div className="max-h-[340px] overflow-auto rounded-md border border-border">
          <table className="w-full border-collapse text-left text-xs tabular-nums">
            <thead className="sticky top-0 bg-canvas text-xs font-medium text-muted">
              <tr className="border-b border-border">
                <th className="px-3 py-2">
                  <button
                    type="button"
                    onClick={() => toggleSort('symbol')}
                    className="inline-flex items-center gap-1 hover:text-primary"
                  >
                    <span>标的</span>
                    <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
                  </button>
                </th>
                <th className="px-2 py-2 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('decile')}
                    className="inline-flex items-center gap-1 hover:text-primary"
                  >
                    <span>十分位</span>
                    <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
                  </button>
                </th>
                <th className="px-2 py-2 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('rank_pct')}
                    className="inline-flex items-center gap-1 hover:text-primary"
                  >
                    <span>分位%</span>
                    <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
                  </button>
                </th>
                <th className="px-2 py-2 text-right">
                  <button
                    type="button"
                    onClick={() => toggleSort('z')}
                    className="inline-flex items-center gap-1 hover:text-primary"
                  >
                    <span>行业中性 z</span>
                    <ArrowUpDown className="h-3 w-3" aria-hidden="true" />
                  </button>
                </th>
                <th className="px-3 py-2 text-right">原始值</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/70">
              {rows.map((r) => (
                <tr
                  key={r.symbol}
                  onClick={() => openQuickFact(r.symbol)}
                  className="cursor-pointer transition-colors hover:bg-hover/60"
                >
                  <td className="px-3 py-1.5 font-mono font-semibold text-info">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation()
                        openQuickFact(r.symbol)
                      }}
                      className="hover:underline"
                    >
                      {r.symbol}
                    </button>
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono">
                    {r.decile != null ? (
                      <StatusBadge
                        tone={r.decile >= 9 ? 'pos' : r.decile <= 2 ? 'neg' : 'neutral'}
                      >
                        D{r.decile}
                      </StatusBadge>
                    ) : (
                      <span className="text-muted">—</span>
                    )}
                  </td>
                  <td className="px-2 py-1.5 text-right font-mono text-secondary">
                    {fmtPct(r.rank_pct, 0)}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1.5 text-right font-mono font-medium',
                      (r.z_sector_neutral ?? 0) > 0
                        ? 'text-pos'
                        : (r.z_sector_neutral ?? 0) < 0
                          ? 'text-neg'
                          : 'text-secondary',
                    )}
                  >
                    {fmtSigned(r.z_sector_neutral, 2)}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono text-secondary">
                    {fmtNum(r.raw, 3)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </ModuleCard>
  )
}
