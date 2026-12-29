import type { CrossAssetMatrixModel } from '@/api/queries'
import { ModuleCard } from '@/components/ModuleCard'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { changeColor, percent } from '@/lib/format'
import { formatShortDate } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { isNum } from './marketFormat'

const ANCHOR_ORDER = ['SPY', 'QQQ', 'IWM', 'EFA', 'TLT', 'GLD', 'DBC', 'UUP'] as const

function readLagSessions(item: object): number {
  const raw = (item as { lag_sessions?: unknown }).lag_sessions
  return typeof raw === 'number' && Number.isFinite(raw) && raw >= 1 ? Math.round(raw) : 0
}

function fmtCorr(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`
}

export function CrossAssetMatrixCard({
  matrix,
}: {
  matrix?: CrossAssetMatrixModel | null
}) {
  const { openQuickFact } = useQuickFact()
  const rawRows = matrix?.rows ?? []

  const rows = [...rawRows].sort((a, b) => {
    const ia = ANCHOR_ORDER.indexOf(a.symbol.toUpperCase() as (typeof ANCHOR_ORDER)[number])
    const ib = ANCHOR_ORDER.indexOf(b.symbol.toUpperCase() as (typeof ANCHOR_ORDER)[number])
    if (ia === -1 && ib === -1) return a.symbol.localeCompare(b.symbol)
    if (ia === -1) return 1
    if (ib === -1) return -1
    return ia - ib
  })

  return (
    <ModuleCard
      moduleId="market:cross-asset-matrix"
      kind="cross_asset_matrix"
      title="跨资产 8 锚表现矩阵"
      subtitle={`截至 ${matrix?.as_of ?? '—'} · 收益 / 200DMA / 63D 对 SPY 相关性`}
      asOf={matrix?.as_of ?? null}
      route="/market?tab=sectors"
      symbols={rows.map((r) => r.symbol)}
      testId="cross-asset-matrix-card"
      getContext={() => ({
        row_count: rows.length,
        summary: matrix?.summary_zh?.slice(0, 100) ?? null,
      })}
    >
      <div className="flex flex-col gap-3">
        {matrix?.summary_zh && (
          <p className="text-xs leading-relaxed text-secondary">{matrix.summary_zh}</p>
        )}

        {rows.length === 0 ? (
          <div className="tb-porcelain px-4 py-6 text-center text-xs text-muted">
            暂无跨资产 8 锚矩阵数据（待日线同步完成后展示 SPY / QQQ / IWM / EFA / TLT / GLD / DBC / UUP）。
          </div>
        ) : (
          <div className="tb-porcelain overflow-x-auto">
            <table className="w-full border-collapse text-table tabular-nums">
              <thead className="bg-elevated text-xs text-secondary">
                <tr className="border-b border-border">
                  <th className="h-9 px-3 text-left font-medium whitespace-nowrap">标的</th>
                  <th className="h-9 px-3 text-right font-medium whitespace-nowrap">1M</th>
                  <th className="h-9 px-3 text-right font-medium whitespace-nowrap">3M</th>
                  <th
                    className="h-9 px-3 text-right font-medium whitespace-nowrap"
                    title="过去 12 个月剔除最近 1 个月的中期动量（12−1）"
                  >
                    12−1
                  </th>
                  <th className="h-9 px-3 text-right font-medium whitespace-nowrap">200DMA</th>
                  <th
                    className="h-9 px-3 text-right font-medium whitespace-nowrap"
                    title="近 63 交易日与 SPY 日收益率相关系数"
                  >
                    63D 对 SPY ρ
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const sym = row.symbol.toUpperCase()
                  const lag = readLagSessions(row)
                  const rowShortDate = formatShortDate(row.as_of)
                  const isBehindMatrix = Boolean(lag === 0 && row.as_of && matrix?.as_of && row.as_of < matrix.as_of)
                  const corr = row.corr_spy_63d
                  const corrCls = !isNum(corr)
                    ? 'text-muted'
                    : sym === 'SPY'
                      ? 'text-secondary'
                      : corr <= -0.2
                        ? 'text-pos'
                        : corr >= 0.7
                          ? 'text-warn'
                          : 'text-primary'
                  return (
                    <tr
                      key={row.symbol}
                      data-testid={`cross-asset-row-${sym}`}
                      className="h-10 border-b border-border last:border-b-0 transition-colors hover:bg-hover/60"
                    >
                      <td className="px-3 py-2 whitespace-nowrap">
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => openQuickFact(row.symbol)}
                            title={`打开 ${row.symbol} 标的速览`}
                            className="rounded border border-border-strong bg-surface px-1.5 py-0.5 font-mono text-xs font-semibold text-primary hover:border-info/50 hover:text-info"
                          >
                            {row.symbol}
                          </button>
                          <span className="text-secondary">{row.label_zh}</span>
                          {lag >= 1 ? (
                            <span
                              data-testid={`cross-asset-lag-badge-${sym}`}
                              title={`数据截至 ${row.as_of ?? '—'}（滞后主盘 ${lag} 交易日）`}
                              className="inline-flex shrink-0"
                            >
                              <StatusBadge tone="stale" className="px-1.5 py-0">
                                T-{lag} · {rowShortDate ?? row.as_of ?? '—'}
                              </StatusBadge>
                            </span>
                          ) : isBehindMatrix ? (
                            <span
                              title={`数据截至 ${row.as_of}`}
                              className="font-mono text-xs text-muted tabular-nums"
                            >
                              {rowShortDate ?? row.as_of}
                            </span>
                          ) : null}
                        </div>
                      </td>
                      <td className={cn('px-3 py-2 text-right font-mono', changeColor(row.ret_1m))}>
                        {percent(row.ret_1m)}
                      </td>
                      <td className={cn('px-3 py-2 text-right font-mono', changeColor(row.ret_3m))}>
                        {percent(row.ret_3m)}
                      </td>
                      <td className={cn('px-3 py-2 text-right font-mono', changeColor(row.ret_12m_ex1m))}>
                        {percent(row.ret_12m_ex1m)}
                      </td>
                      <td className="px-3 py-2 text-right whitespace-nowrap">
                        {row.above_200dma === true ? (
                          <StatusBadge tone="pos">上方</StatusBadge>
                        ) : row.above_200dma === false ? (
                          <StatusBadge tone="neg">下方</StatusBadge>
                        ) : (
                          <span className="text-muted">—</span>
                        )}
                      </td>
                      <td className={cn('px-3 py-2 text-right font-mono font-medium', corrCls)}>
                        {fmtCorr(corr)}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </ModuleCard>
  )
}
