import { ArrowRight, BellRing, ExternalLink } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { Section, Segmented, type SegmentedOption, StatusBadge, type StatusBadgeTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  formatAlertKindLabel,
  formatBucketLabel,
  type RadarWatchlistAlert,
  tradingViewChartUrl,
} from './radarContracts'

function severityMeta(severity: string | null | undefined): { tone: StatusBadgeTone; label: string; border: string } {
  const s = (severity ?? '').trim().toLowerCase()
  if (s === 'high' || s === 'critical' || s === 'error') {
    return { tone: 'neg', label: '重点关注', border: 'border-rose-500/30' }
  }
  if (s === 'warn' || s === 'warning' || s === 'medium') {
    return { tone: 'warn', label: '条件触发', border: 'border-amber-500/30' }
  }
  return { tone: 'info', label: '观察提醒', border: 'border-border' }
}

/**
 * Layer 3 of the v7.0 `/radar` 3-Layer Battle Desk:
 * Watchlist (`Plan` / `Portfolio`) symbol alerts — valuation triggers, 5Y extremes,
 * earnings windows, and ticker news catalysts with QuickFactDrawer, `/valuation?symbol=<SYM>`,
 * and TradingView deep-link.
 */
export function WatchlistSymbolAlertsPanel({
  alerts,
}: {
  alerts: readonly RadarWatchlistAlert[]
}) {
  const { openQuickFact } = useQuickFact()
  const [bucketFilter, setBucketFilter] = useState<'all' | string>('all')

  const bucketOptions = useMemo<SegmentedOption<string>[]>(() => {
    const counts = new Map<string, number>()
    for (const a of alerts) {
      const k = (a.list_bucket || 'watch').trim().toLowerCase()
      counts.set(k, (counts.get(k) ?? 0) + 1)
    }
    if (counts.size <= 1) return []
    const opts: SegmentedOption<string>[] = [{ value: 'all', label: `全部 (${alerts.length})` }]
    for (const [k, n] of counts.entries()) {
      opts.push({ value: k, label: `${formatBucketLabel(k)} (${n})` })
    }
    return opts
  }, [alerts])

  const visibleAlerts = useMemo(() => {
    if (bucketFilter === 'all') return alerts
    return alerts.filter((a) => (a.list_bucket || 'watch').trim().toLowerCase() === bucketFilter)
  }, [alerts, bucketFilter])

  return (
    <Section
      ariaLabel="自选观察池条件提醒"
      title={
        <span className="inline-flex items-center gap-2">
          <BellRing className="h-4 w-4 text-warn" aria-hidden="true" />
          <span>自选标的提醒（Plan / Portfolio）</span>
        </span>
      }
      subtitle={alerts.length > 0 ? `触发 ${alerts.length} 项监控条件` : '估值触发 · 5Y 极值 · 财报窗口 · 个股催化'}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {bucketOptions.length > 0 && (
            <Segmented
              ariaLabel="自选池分组筛选"
              size="xs"
              value={bucketFilter}
              options={bucketOptions}
              onChange={setBucketFilter}
            />
          )}
          <Link
            to="/valuation?filter=attention"
            className="inline-flex items-center gap-1 text-xs font-medium text-info hover:underline"
          >
            <span>估值研究台</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      }
      divided={false}
    >
      {visibleAlerts.length === 0 ? (
        <div className="tb-glass flex flex-wrap items-center justify-between gap-2 rounded-xl px-4 py-3 text-xs text-secondary">
          <span>自选观察池（Plan / Portfolio）暂无触发条件提醒</span>
          <Link to="/valuation" className="inline-flex items-center gap-1 font-medium text-info hover:underline">
            <span>前往估值事实核对</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {visibleAlerts.map((alert, idx) => {
            const sym = alert.symbol.trim().toUpperCase()
            const sev = severityMeta(alert.severity)
            const bucketLabel = formatBucketLabel(alert.list_bucket)
            const kindLabel = formatAlertKindLabel(alert.kind)
            return (
              <article
                key={`${sym}-${alert.kind}-${idx}`}
                aria-label={`自选提醒 ${sym}`}
                className={cn('tb-glass flex flex-col justify-between gap-2.5 rounded-xl p-3.5 text-xs', sev.border)}
              >
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <button
                        type="button"
                        onClick={() => openQuickFact(sym)}
                        aria-label={`打开 ${sym} 标的速览`}
                        className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-table font-semibold text-info transition-colors hover:border-sky-400/60 hover:bg-hover"
                      >
                        {sym}
                      </button>
                      {alert.name && <span className="truncate text-secondary">{alert.name}</span>}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <StatusBadge tone="neutral">{bucketLabel}</StatusBadge>
                      <StatusBadge tone={sev.tone}>{kindLabel}</StatusBadge>
                    </div>
                  </div>

                  <button
                    type="button"
                    onClick={() => openQuickFact(sym)}
                    className="block w-full text-left"
                  >
                    <div className="text-table font-semibold text-primary hover:text-info">{alert.title}</div>
                    <p className="mt-0.5 leading-relaxed text-secondary">{alert.detail}</p>
                  </button>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/80 pt-2 text-xs tabular-nums">
                  <span className="font-mono text-muted">
                    {alert.metric_value != null && Number.isFinite(alert.metric_value)
                      ? `读数 ${alert.metric_value.toFixed(2)}`
                      : ''}
                    {alert.metric_value != null && alert.as_of ? ' · ' : ''}
                    {alert.as_of ?? ''}
                  </span>
                  <div className="flex items-center gap-3">
                    <Link
                      to={`/valuation?symbol=${encodeURIComponent(sym)}`}
                      className="inline-flex items-center gap-1 font-medium text-info hover:underline"
                    >
                      <span>估值事实</span>
                      <ArrowRight className="h-3 w-3" aria-hidden="true" />
                    </Link>
                    <a
                      href={tradingViewChartUrl(sym)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 font-medium text-secondary hover:text-primary hover:underline"
                    >
                      <span>在 TradingView 打开 ↗</span>
                      <ExternalLink className="h-3 w-3" aria-hidden="true" />
                    </a>
                  </div>
                </div>
              </article>
            )
          })}
        </div>
      )}
    </Section>
  )
}
