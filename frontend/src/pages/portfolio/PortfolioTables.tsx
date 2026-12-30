import { BellRing, Check, ChevronDown, ChevronRight, FileText, Plus, Trash2, X } from 'lucide-react'
import { Fragment } from 'react'
import type { WatchlistTriggerItem } from '@/api/queries'
import { StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { changeColor, price } from '@/lib/format'
import { cn } from '@/lib/utils'
import { classifyEarningsWindow, WATCHLIST_BUCKET_LABELS } from '@/lib/watchlistLabels'
import type { CabinetDossierEntry, PortfolioRowBucket, PortfolioWorkbenchRow } from './portfolioData'
import { InlineTriggerEditor } from './TriggerComposerCard'

const fmtSignedPct = (v: number | null | undefined, d = 1): string =>
  v != null && Number.isFinite(v) ? `${v > 0 ? '+' : ''}${v.toFixed(d)}%` : '—'

const DOSSIER_TONE: Record<PortfolioWorkbenchRow['dossier']['state'], StatusBadgeTone> = {
  pending: 'info',
  fresh: 'pos',
  review_due: 'warn',
  stale: 'neg',
  none: 'neutral',
}

const DOSSIER_LABEL: Record<PortfolioWorkbenchRow['dossier']['state'], string> = {
  pending: '待审',
  fresh: '有效',
  review_due: '待复核',
  stale: '过期',
  none: '无档案',
}

function fmtTargetPill(row: PortfolioWorkbenchRow): string | null {
  const { bear, base, bull } = row.dossier
  if (bear == null && base == null && bull == null) return null
  const fmt = (v: number | null) => (v != null ? `$${v.toFixed(0)}` : '—')
  return `${fmt(bear)} / ${fmt(base)} / ${fmt(bull)}`
}

export function PortfolioInstrumentTable({
  rows,
  triggersBySymbol,
  expandedSymbol,
  onToggleExpand,
  onOpenQuickFact,
  onQueueMove,
  onQueueRemove,
  sidecarOnline,
  showCsDecile,
}: {
  rows: readonly PortfolioWorkbenchRow[]
  triggersBySymbol: ReadonlyMap<string, readonly WatchlistTriggerItem[]>
  expandedSymbol: string | null
  onToggleExpand: (symbol: string) => void
  onOpenQuickFact: (symbol: string) => void
  onQueueMove: (symbol: string, toBucket: PortfolioRowBucket) => void
  onQueueRemove: (symbol: string) => void
  sidecarOnline: boolean
  showCsDecile: boolean
}) {
  if (rows.length === 0) {
    return (
      <div className="rounded-md border border-dashed border-border-strong px-6 py-10 text-center text-xs text-muted">
        当前筛选下无自选标的。可在上方添加代码或粘贴 TradingView 列表。
      </div>
    )
  }

  return (
    <div className="overflow-x-auto rounded-md border border-border bg-surface">
      <table className="w-full border-collapse text-left text-xs tabular-nums">
        <thead>
          <tr className="border-b border-border bg-canvas/70 text-xs font-medium text-muted">
            <th className="px-3 py-2">标的</th>
            <th className="px-2 py-2">池</th>
            <th className="px-2 py-2 text-right">现价</th>
            <th className="px-2 py-2 text-right">1D / 20D</th>
            <th className="px-2 py-2 text-right">EMA20 偏离</th>
            <th className="px-2 py-2 text-right">ATR14%</th>
            <th className="px-2 py-2 text-right">财报</th>
            <th className="px-2 py-2 text-center">提醒</th>
            <th className="px-2 py-2">TA 档案</th>
            {showCsDecile && <th className="px-2 py-2 text-center">截面分位</th>}
            <th className="px-3 py-2 text-right">队列操作</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/70">
          {rows.map((row) => {
            const expanded = expandedSymbol === row.symbol
            const rowTriggers = triggersBySymbol.get(row.symbol) ?? []
            const earnWin = classifyEarningsWindow(row.earnings_countdown_days)
            const targetPill = fmtTargetPill(row)
            return (
              <Fragment key={row.symbol}>
                <tr className={cn('transition-colors hover:bg-hover/60', expanded && 'bg-hover/40')}>
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() => onOpenQuickFact(row.symbol)}
                      className="inline-flex items-center gap-1.5 text-left"
                    >
                      <span className="font-mono font-semibold text-info hover:underline">{row.symbol}</span>
                      {row.name && row.name !== row.symbol && (
                        <span className="max-w-[140px] truncate text-muted">{row.name}</span>
                      )}
                    </button>
                  </td>
                  <td className="px-2 py-2">
                    <select
                      aria-label={`${row.symbol} 目标池`}
                      value={row.bucket}
                      onChange={(e) => onQueueMove(row.symbol, e.target.value as PortfolioRowBucket)}
                      className="h-6 rounded border border-border bg-canvas px-1.5 text-xs text-secondary"
                    >
                      <option value="portfolio">{WATCHLIST_BUCKET_LABELS.portfolio}</option>
                      <option value="plan">{WATCHLIST_BUCKET_LABELS.plan}</option>
                      <option value="watch">{WATCHLIST_BUCKET_LABELS.watch}</option>
                    </select>
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-primary">
                    {row.price != null ? `$${price(row.price)}` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono">
                    <span className={changeColor(row.ret_1d_pct)}>{fmtSignedPct(row.ret_1d_pct)}</span>
                    <span className="mx-1 text-muted">/</span>
                    <span className={changeColor(row.ret_20d_pct)}>{fmtSignedPct(row.ret_20d_pct)}</span>
                  </td>
                  <td className={cn('px-2 py-2 text-right font-mono', changeColor(row.vs_ema20_pct))}>
                    {fmtSignedPct(row.vs_ema20_pct)}
                  </td>
                  <td className="px-2 py-2 text-right font-mono text-secondary">
                    {row.atr14_pct != null ? `${row.atr14_pct.toFixed(1)}%` : '—'}
                  </td>
                  <td className="px-2 py-2 text-right font-mono">
                    {row.earnings_countdown_days != null ? (
                      <span className={earnWin?.level === 'high' ? 'font-semibold text-neg' : 'text-secondary'}>
                        {row.earnings_countdown_days}d
                      </span>
                    ) : (
                      <span className="text-muted">—</span>
                    )}
                  </td>
                  <td className="px-2 py-2 text-center">
                    <button
                      type="button"
                      aria-expanded={expanded}
                      aria-label={`展开 ${row.symbol} 条件提醒`}
                      onClick={() => onToggleExpand(row.symbol)}
                      className={cn(
                        'inline-flex h-6 items-center gap-1 rounded border px-1.5 font-mono text-xs transition-colors',
                        row.fired_trigger_count > 0
                          ? 'border-neg/40 bg-neg/10 text-neg'
                          : 'border-border bg-canvas text-secondary hover:bg-hover',
                      )}
                    >
                      {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                      <BellRing className="h-3 w-3" aria-hidden="true" />
                      <span>{rowTriggers.length || row.active_trigger_count}</span>
                    </button>
                  </td>
                  <td className="px-2 py-2">
                    <button
                      type="button"
                      onClick={() => onOpenQuickFact(row.symbol)}
                      className="inline-flex flex-wrap items-center gap-1.5 text-left"
                    >
                      <StatusBadge tone={DOSSIER_TONE[row.dossier.state]}>
                        {DOSSIER_LABEL[row.dossier.state]}
                        {row.dossier.version != null ? ` v${row.dossier.version}` : ''}
                      </StatusBadge>
                      {targetPill && (
                        <span className="font-mono text-xs text-secondary">{targetPill}</span>
                      )}
                    </button>
                  </td>
                  {showCsDecile && (
                    <td className="px-2 py-2 text-center font-mono text-secondary">
                      {row.csDecile != null ? `D${row.csDecile}` : '—'}
                    </td>
                  )}
                  <td className="px-3 py-2 text-right">
                    <button
                      type="button"
                      onClick={() => onQueueRemove(row.symbol)}
                      aria-label={`将 ${row.symbol} 加入待移除`}
                      className="inline-flex h-6 items-center gap-1 rounded border border-border px-1.5 text-muted transition-colors hover:border-neg/40 hover:text-neg"
                    >
                      <Trash2 className="h-3 w-3" aria-hidden="true" />
                    </button>
                  </td>
                </tr>
                {expanded && (
                  <tr>
                    <td colSpan={showCsDecile ? 11 : 10} className="p-0">
                      <InlineTriggerEditor
                        symbol={row.symbol}
                        triggers={rowTriggers}
                        sidecarOnline={sidecarOnline}
                      />
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

export function DossierCabinetSection({
  entries,
  filter,
  onFilterChange,
  onOpenQuickFact,
  onAddToWatchlist,
  onDecidePending,
  sidecarOnline,
}: {
  entries: readonly CabinetDossierEntry[]
  filter: 'all' | 'active' | 'pending_review' | 'archived'
  onFilterChange: (next: 'all' | 'active' | 'pending_review' | 'archived') => void
  onOpenQuickFact: (symbol: string) => void
  onAddToWatchlist: (symbol: string) => void
  onDecidePending: (entry: CabinetDossierEntry, action: 'approve' | 'reject') => void
  sidecarOnline: boolean
}) {
  const visible = filter === 'all' ? entries : entries.filter((e) => e.status === filter)
  const counts = {
    all: entries.length,
    active: entries.filter((e) => e.status === 'active').length,
    pending_review: entries.filter((e) => e.status === 'pending_review').length,
    archived: entries.filter((e) => e.status === 'archived').length,
  }

  return (
    <section
      aria-label="研究档案柜"
      data-testid="dossier-cabinet"
      className="space-y-3 rounded-lg border border-border bg-surface p-4"
    >
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-accent-violet" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-primary">研究档案柜（TA `dossier/1`）</h2>
          <StatusBadge tone="neutral">{entries.length} 份</StatusBadge>
        </div>
        <div className="flex flex-wrap items-center gap-1 text-xs">
          {(
            [
              ['all', '全部'],
              ['active', '生效中'],
              ['pending_review', '待审'],
              ['archived', '已归档'],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => onFilterChange(key)}
              className={cn(
                'rounded-md border px-2 py-1 transition-colors',
                filter === key
                  ? 'border-info/50 bg-info/10 font-medium text-info'
                  : 'border-border bg-canvas text-secondary hover:bg-hover',
              )}
            >
              {label} ({counts[key]})
            </button>
          ))}
        </div>
      </header>

      {visible.length === 0 ? (
        <div className="rounded border border-dashed border-border-strong px-4 py-6 text-center text-xs text-muted">
          当前筛选下无研究档案。
        </div>
      ) : (
        <div className="overflow-x-auto rounded-md border border-border">
          <table className="w-full border-collapse text-left text-xs tabular-nums">
            <thead>
              <tr className="border-b border-border bg-canvas/70 text-xs font-medium text-muted">
                <th className="px-3 py-2">标的 / 版本</th>
                <th className="px-2 py-2">状态</th>
                <th className="px-2 py-2">Bear / Base / Bull</th>
                <th className="px-2 py-2 text-right">复核倒计时</th>
                <th className="px-2 py-2">新财报/文件</th>
                <th className="px-3 py-2 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/70">
              {visible.map((e) => {
                const statusTone: StatusBadgeTone =
                  e.status === 'pending_review' ? 'info' : e.status === 'active' ? 'pos' : 'stale'
                const statusLabel =
                  e.status === 'pending_review' ? '待审' : e.status === 'active' ? '生效中' : '已归档'
                const fmtD = (v: number | null) => (v != null ? `$${v.toFixed(0)}` : '—')
                return (
                  <tr key={`${e.symbol}-v${e.version}-${e.status}`} className="hover:bg-hover/50">
                    <td className="px-3 py-2">
                      <button
                        type="button"
                        onClick={() => onOpenQuickFact(e.symbol)}
                        className="inline-flex items-center gap-1.5 text-left"
                      >
                        <span className="font-mono font-semibold text-info hover:underline">{e.symbol}</span>
                        <span className="font-mono text-muted">v{e.version}</span>
                        <span className="max-w-[200px] truncate text-secondary">{e.title}</span>
                      </button>
                    </td>
                    <td className="px-2 py-2">
                      <StatusBadge tone={statusTone}>{statusLabel}</StatusBadge>
                    </td>
                    <td className="px-2 py-2 font-mono text-secondary">
                      {fmtD(e.bearTarget)} / <strong className="text-primary">{fmtD(e.baseTarget)}</strong> /{' '}
                      {fmtD(e.bullTarget)}
                      {e.baseUpsidePct != null && (
                        <span className={cn('ml-1.5', changeColor(e.baseUpsidePct))}>
                          ({fmtSignedPct(e.baseUpsidePct)})
                        </span>
                      )}
                    </td>
                    <td className="px-2 py-2 text-right font-mono">
                      {e.reviewDaysLeft != null ? (
                        <span className={e.reviewDaysLeft < 0 ? 'font-semibold text-neg' : 'text-secondary'}>
                          {e.reviewDaysLeft < 0 ? `逾期 ${Math.abs(e.reviewDaysLeft)}d` : `剩 ${e.reviewDaysLeft}d`}
                        </span>
                      ) : (
                        <span className="text-muted">{e.reviewBy}</span>
                      )}
                    </td>
                    <td className="px-2 py-2">
                      <div className="flex flex-wrap items-center gap-1">
                        {e.filingSinceResearch && <StatusBadge tone="warn">新文件</StatusBadge>}
                        {e.earningsSinceResearch && <StatusBadge tone="warn">新财报</StatusBadge>}
                        {e.invalidateFiredCount > 0 && (
                          <StatusBadge tone="neg">失效 {e.invalidateFiredCount}</StatusBadge>
                        )}
                        {!e.filingSinceResearch && !e.earningsSinceResearch && e.invalidateFiredCount === 0 && (
                          <span className="text-muted">—</span>
                        )}
                      </div>
                    </td>
                    <td className="px-3 py-2 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        {e.status === 'pending_review' && (
                          <>
                            <button
                              type="button"
                              disabled={!sidecarOnline}
                              onClick={() => onDecidePending(e, 'approve')}
                              aria-label={`采纳 ${e.symbol} 待审档案`}
                              className="inline-flex h-6 items-center gap-1 rounded border border-pos/40 bg-pos/10 px-2 text-xs font-medium text-pos hover:bg-pos/20 disabled:opacity-45"
                            >
                              <Check className="h-3 w-3" aria-hidden="true" />
                              <span>采纳</span>
                            </button>
                            <button
                              type="button"
                              disabled={!sidecarOnline}
                              onClick={() => onDecidePending(e, 'reject')}
                              aria-label={`打回 ${e.symbol} 待审档案`}
                              className="inline-flex h-6 items-center gap-1 rounded border border-neg/40 bg-neg/10 px-2 text-xs font-medium text-neg hover:bg-neg/20 disabled:opacity-45"
                            >
                              <X className="h-3 w-3" aria-hidden="true" />
                              <span>打回</span>
                            </button>
                          </>
                        )}
                        {e.inWatchlistBucket == null && (
                          <button
                            type="button"
                            onClick={() => onAddToWatchlist(e.symbol)}
                            className="inline-flex h-6 items-center gap-1 rounded border border-info/40 bg-info/10 px-2 text-xs font-medium text-info hover:bg-info/20"
                          >
                            <Plus className="h-3 w-3" aria-hidden="true" />
                            <span>加入自选</span>
                          </button>
                        )}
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
