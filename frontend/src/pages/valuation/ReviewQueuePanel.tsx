import { ArrowRight, RefreshCw } from 'lucide-react'
import type { DossierSummaryItem } from '@/api/queries'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import {
  type ReviewReasonFilter,
  compareReviewQueue,
  dossierReviewReasons,
  fmtSignedPct,
  freshnessLabel,
  isDossierReviewNeeded,
  matchesReviewReasonFilter,
} from './helpers'
import { TargetRangeMiniGauge } from './TargetRangeGauge'

const REASON_FILTERS: { key: ReviewReasonFilter; label: string }[] = [
  { key: 'all', label: '全部待复核' },
  { key: 'fired', label: '已触发' },
  { key: 'earnings', label: '财报后未复核' },
  { key: 'drift', label: '价格漂移 ≥25%' },
  { key: 'overdue', label: '超复核期 / 已过期' },
]

export function ReviewQueuePanel({
  items,
  reasonFilter,
  onReasonFilterChange,
  onSelectDossier,
  onRefreshSymbol,
  refreshingSymbol,
  watchlistSymbols,
}: {
  items: DossierSummaryItem[]
  reasonFilter: ReviewReasonFilter
  onReasonFilterChange: (next: ReviewReasonFilter) => void
  onSelectDossier: (symbol: string, inWatchlist: boolean) => void
  onRefreshSymbol: (symbol: string) => void
  refreshingSymbol: string | null
  watchlistSymbols: Set<string>
}) {
  const activeReviewItems = items.filter(isDossierReviewNeeded).sort(compareReviewQueue)
  const visible = activeReviewItems.filter((ds) => matchesReviewReasonFilter(ds, reasonFilter))

  const countByFilter = (key: ReviewReasonFilter) =>
    activeReviewItems.filter((ds) => matchesReviewReasonFilter(ds, key)).length

  return (
    <section aria-label="待复核队列" className="flex flex-col gap-2.5 rounded-lg border bg-background p-3 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b pb-2">
        <div>
          <h2 className="text-sm font-semibold text-foreground">
            研究档案批量复核队列 ({activeReviewItems.length})
          </h2>
          <p className="mt-0.5 text-[11px] text-muted-foreground">
            汇总全部已生效且触发重定价/失效条件、财报后未复核、价格漂移 ≥25% 或超复核期的档案，按风险优先级排序，方便财报季后批量逐只复核。
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="复核原因筛选">
          {REASON_FILTERS.map((f) => {
            const cnt = countByFilter(f.key)
            const active = reasonFilter === f.key
            return (
              <button
                key={f.key}
                type="button"
                aria-pressed={active}
                onClick={() => onReasonFilterChange(f.key)}
                className={cn(
                  'rounded px-2 py-0.5 text-[11px] tabular-nums transition-colors',
                  active
                    ? 'bg-foreground font-medium text-background'
                    : 'bg-neutral-100 text-neutral-700 hover:bg-neutral-200',
                )}
              >
                {f.label} ({cnt})
              </button>
            )
          })}
        </div>
      </div>

      {visible.length === 0 ? (
        <div className="py-6 text-center text-xs text-muted-foreground">
          {activeReviewItems.length === 0
            ? '当前所有生效研究档案均处于新鲜且未触发状态，暂无待复核项。'
            : '当前复核原因筛选下无待处理档案。'}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-xs tabular-nums">
            <thead className="bg-neutral-50 text-left text-[11px] text-muted-foreground">
              <tr className="border-b">
                <th className="px-2.5 py-2 font-medium">代码 / 档案标题</th>
                <th className="px-2 py-2 font-medium">待复核原因</th>
                <th className="px-2 py-2 text-right font-medium">现价</th>
                <th className="px-2 py-2 text-right font-medium">Base 目标 / 空间</th>
                <th className="px-2 py-2 font-medium">Bear──现价──Bull</th>
                <th className="px-2 py-2 font-medium">研究日 / 复核截止</th>
                <th className="px-2.5 py-2 text-right font-medium">操作</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((ds) => {
                const reasons = dossierReviewReasons(ds)
                const fresh = freshnessLabel(ds.freshness_state)
                const inWatch = watchlistSymbols.has(ds.symbol)
                const isBusy = refreshingSymbol === ds.symbol
                return (
                  <tr
                    key={ds.symbol}
                    data-review-symbol={ds.symbol}
                    onClick={() => onSelectDossier(ds.symbol, inWatch)}
                    className="cursor-pointer border-b last:border-b-0 transition-colors hover:bg-neutral-50"
                  >
                    <td className="px-2.5 py-2 whitespace-nowrap">
                      <div className="flex items-center gap-1.5">
                        <span className="font-semibold text-foreground">{ds.symbol}</span>
                        <span className="rounded border bg-neutral-50 px-1 py-0 text-[10px] text-muted-foreground">
                          v{ds.version}
                        </span>
                        <span className={cn('rounded border px-1 py-0 text-[10px]', fresh.cls)}>
                          {fresh.text}
                        </span>
                      </div>
                      <div className="mt-0.5 max-w-[230px] truncate text-[11px] text-muted-foreground" title={ds.title}>
                        {ds.title}
                      </div>
                    </td>
                    <td className="px-2 py-2">
                      <div className="flex flex-wrap gap-1">
                        {reasons.map((r) => (
                          <span
                            key={r.key}
                            className={cn(
                              'rounded border px-1.5 py-0.5 text-[10px] font-medium whitespace-nowrap',
                              r.tone === 'red'
                                ? 'border-red-300 bg-red-50 text-red-800'
                                : 'border-amber-300 bg-amber-50 text-amber-900',
                            )}
                          >
                            {r.label}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="px-2 py-2 text-right font-medium whitespace-nowrap">{price(ds.price)}</td>
                    <td className="px-2 py-2 text-right whitespace-nowrap">
                      <div className="font-medium text-foreground">{price(ds.base_target)}</div>
                      <div className={cn('text-[11px] font-medium', changeColor(ds.base_upside_pct))}>
                        {fmtSignedPct(ds.base_upside_pct, 1)}
                      </div>
                    </td>
                    <td className="px-2 py-2 whitespace-nowrap">
                      <TargetRangeMiniGauge summary={ds} />
                    </td>
                    <td className="px-2 py-2 whitespace-nowrap text-[11px] text-muted-foreground">
                      <div>研究：{ds.research_as_of}</div>
                      <div className={cn(ds.review_overdue && 'font-medium text-amber-800')}>
                        复核：{ds.review_by}
                      </div>
                    </td>
                    <td
                      className="px-2.5 py-2 text-right whitespace-nowrap"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => onRefreshSymbol(ds.symbol)}
                          className="inline-flex items-center gap-1 rounded border border-neutral-300 bg-background px-2 py-1 text-[11px] text-foreground hover:bg-neutral-100 disabled:opacity-50"
                        >
                          <RefreshCw className={cn('h-3 w-3', isBusy && 'animate-spin')} aria-hidden="true" />
                          <span>{isBusy ? '补拉中…' : '补拉数据'}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => onSelectDossier(ds.symbol, inWatch)}
                          className="inline-flex items-center gap-0.5 rounded bg-foreground px-2 py-1 text-[11px] font-medium text-background hover:opacity-90"
                        >
                          <span>进入复核</span>
                          <ArrowRight className="h-3 w-3" aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
