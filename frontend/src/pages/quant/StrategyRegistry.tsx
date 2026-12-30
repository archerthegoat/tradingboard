import { ChevronDown, ChevronRight, ShieldAlert, ShieldCheck } from 'lucide-react'
import { useMemo, useState } from 'react'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import {
  extractDsrTrialCount,
  extractDsrValue,
  fmtNum,
  fmtSigned,
  isArchivedStatus,
  type StrategiesRegistryResponse,
  type StrategyRegistryItem,
} from './quantHelpers'

function statusMeta(status: string): { label: string; tone: StatusBadgeTone } {
  if (status === 'promoted') return { label: '已晋升', tone: 'pos' }
  if (status === 'archived_legacy_protocol') return { label: '旧协议归档', tone: 'neutral' }
  if (status === 'archived') return { label: '已归档', tone: 'neutral' }
  if (status === 'backtested') return { label: '已回测', tone: 'info' }
  if (status === 'unpublished') return { label: '已下线', tone: 'warn' }
  return { label: '候选草稿', tone: 'neutral' }
}

function isActiveV16Candidate(item: StrategyRegistryItem): boolean {
  if (isArchivedStatus(item.status)) return false
  const proto = item.latest_trial?.protocol_version
  return (
    item.status === 'promoted' ||
    proto === 'strategy-proto-v1.6' ||
    item.key === 'p1_macro_4pillar_overlay' ||
    item.key === 'p2_spx_qqq_tsmom' ||
    item.latest_trial == null
  )
}

export function StrategyRegistry({
  data,
  isPending,
}: {
  data: StrategiesRegistryResponse | null | undefined
  isPending: boolean
}) {
  const [showLegacy, setShowLegacy] = useState(false)
  const items = useMemo(() => data?.items ?? [], [data?.items])

  const activeItems = useMemo(() => items.filter(isActiveV16Candidate), [items])
  const archivedItems = useMemo(() => items.filter((it) => isArchivedStatus(it.status)), [items])
  const otherItems = useMemo(
    () => items.filter((it) => !isActiveV16Candidate(it) && !isArchivedStatus(it.status)),
    [items],
  )

  const totalDsrM = useMemo(() => {
    let reportedMax = 0
    for (const it of items) {
      const m = extractDsrTrialCount(it)
      if (m != null && m > reportedMax) reportedMax = m
    }
    return Math.max(reportedMax, items.length)
  }, [items])

  return (
    <ModuleCard
      moduleId="quant:strategy-registry"
      kind="quant_strategy_registry"
      title="策略注册表"
      subtitle="strategy-proto-v1.6 候选池 · 归档遗留行永久计入 DSR 试验总数 M"
      route="/quant"
      testId="quant-strategy-registry"
      getContext={() => ({
        protocol: data?.protocol_version ?? 'strategy-proto-v1.6',
        active_count: activeItems.length,
        archived_count: archivedItems.length,
        dsr_m_total: totalDsrM,
        chain_valid: data?.chain_valid ?? true,
      })}
      actions={
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <StatusBadge tone="info">DSR M = {totalDsrM}</StatusBadge>
          {data?.chain_valid === false ? (
            <StatusBadge tone="neg">
              <ShieldAlert className="mr-1 h-3 w-3" aria-hidden="true" />
              哈希链异常
            </StatusBadge>
          ) : (
            <StatusBadge tone="pos">
              <ShieldCheck className="mr-1 h-3 w-3" aria-hidden="true" />
              账本完整
            </StatusBadge>
          )}
        </div>
      }
      bodyClassName="space-y-3"
    >
      {isPending && !data ? (
        <div className="py-6 text-center text-xs text-muted">正在加载策略注册表…</div>
      ) : activeItems.length === 0 && otherItems.length === 0 ? (
        <div className="rounded-md border border-dashed border-border-strong px-4 py-6 text-center text-xs text-muted">
          暂无活跃 `strategy-proto-v1.6` 候选策略。
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full border-collapse text-left text-xs tabular-nums">
            <thead className="bg-canvas text-xs font-medium text-muted">
              <tr className="border-b border-border">
                <th className="px-3 py-2">策略 Key / 版本</th>
                <th className="px-2 py-2">协议</th>
                <th className="px-2 py-2">状态</th>
                <th className="px-2 py-2">Dev 结论</th>
                <th className="px-2 py-2 text-right">exIR</th>
                <th className="px-2 py-2 text-right">MDD%</th>
                <th className="px-3 py-2 text-right">DSR</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/70">
              {[...activeItems, ...otherItems].map((it) => {
                const sm = statusMeta(it.status)
                const dsr = extractDsrValue(it)
                return (
                  <tr key={it.id} className="hover:bg-hover/50">
                    <td className="px-3 py-1.5">
                      <span className="font-mono font-semibold text-primary">{it.key}</span>
                      <span className="ml-1.5 font-mono text-muted">v{it.version}</span>
                      {it.hypothesis_family && (
                        <div className="text-xs text-muted">{it.hypothesis_family}</div>
                      )}
                    </td>
                    <td className="px-2 py-1.5 font-mono text-xs text-secondary">
                      {it.latest_trial?.protocol_version ?? 'strategy-proto-v1.6'}
                    </td>
                    <td className="px-2 py-1.5">
                      <StatusBadge tone={sm.tone}>{sm.label}</StatusBadge>
                    </td>
                    <td className="px-2 py-1.5 font-mono text-xs text-secondary">
                      {it.latest_trial?.verdict ?? '待跑 Dev'}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-secondary">
                      {fmtSigned(it.excess_ir_b, 2)}
                    </td>
                    <td className="px-2 py-1.5 text-right font-mono text-secondary">
                      {it.max_dd_pct != null ? `${it.max_dd_pct.toFixed(1)}%` : '—'}
                    </td>
                    <td className="px-3 py-1.5 text-right font-mono text-primary">
                      {fmtNum(dsr, 3)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Collapsed archived legacy count preserving honest DSR trial denominator M */}
      <div className="rounded-md border border-border bg-canvas/50 text-xs">
        <button
          type="button"
          aria-expanded={showLegacy}
          onClick={() => setShowLegacy((v) => !v)}
          className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-secondary hover:bg-hover/60"
        >
          <span className="inline-flex items-center gap-1.5 font-medium">
            {showLegacy ? (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            <span>已归档遗留策略：{archivedItems.length} 条</span>
          </span>
          <span className="font-mono text-xs text-muted">
            全部计入 DSR 试验总数 M = {totalDsrM}（永不删行）
          </span>
        </button>
        {showLegacy && (
          <div className="border-t border-border px-3 py-2">
            {archivedItems.length === 0 ? (
              <span className="text-muted">无已归档遗留策略。</span>
            ) : (
              <ul className="space-y-1">
                {archivedItems.map((it) => (
                  <li
                    key={it.id}
                    className="flex flex-wrap items-center justify-between gap-2 font-mono text-xs text-muted"
                  >
                    <span>
                      {it.key} v{it.version}
                    </span>
                    <span>
                      {it.status} · {it.latest_trial?.protocol_version ?? 'legacy'}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </ModuleCard>
  )
}
