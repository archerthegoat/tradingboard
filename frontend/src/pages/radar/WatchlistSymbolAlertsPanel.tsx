import { ArrowRight, BellRing, CheckCircle2 } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { StatusGem, type StatusGemTone } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { classifyEarningsWindow } from '@/lib/watchlistLabels'
import { isNum } from '@/pages/market/marketFormat'
import {
  formatAlertKindLabel,
  type QuickFactPendingDossierReviewModel,
  type RadarWatchlistAlert,
  type RadarWatchlistOverviewItemModel,
} from './radarContracts'

type AlertSeverity = 'red' | 'warn' | 'info' | 'pos'

type UrgentExceptionItem = {
  id: string
  severity: AlertSeverity
  category: 'dossier' | 'trigger' | 'move' | 'earnings' | 'ticker_catalyst'
  symbol?: string
  badge: string
  title: string
  detail?: string
  to?: string
}

const BIG_MOVE_THRESHOLD_PCT = 4.0
const SEVERITY_RANK: Record<AlertSeverity, number> = { red: 0, warn: 1, info: 2, pos: 3 }

function isCoreBucket(raw: string | null | undefined): boolean {
  const b = (raw ?? '').trim().toLowerCase()
  return b === 'portfolio' || b === 'plan'
}

function stripLeadingSymbol(title: string, symbol: string): string {
  const clean = title.trim()
  const escaped = symbol.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const re = new RegExp(`^${escaped}(?:\\s*催化[:：]\\s*|\\s*·\\s*|\\s+)`, 'i')
  const stripped = clean.replace(re, '').trim()
  return stripped || clean
}

function severityToGemTone(severity: AlertSeverity): StatusGemTone {
  if (severity === 'red') return 'neg'
  if (severity === 'pos') return 'pos'
  if (severity === 'info') return 'neutral'
  return 'warn'
}

function resolveCatalystSeverity(alert: RadarWatchlistAlert): AlertSeverity {
  const sentiment = isNum(alert.sentiment) ? alert.sentiment : null
  if (sentiment != null && sentiment > 0) return 'pos'
  if (sentiment != null && sentiment < 0) {
    return alert.severity === 'high' ? 'red' : 'warn'
  }
  return 'warn'
}

/**
 * Compact Polarity-Aware Watchlist & Action Strip for Tab 1 (`/radar`) Right Column:
 * ONLY surfaces actionable core (`portfolio` / `plan`) ticker items (strictly excludes `watch`, strategies & macro events):
 * 1. Pending dossiers (`待审研报`)
 * 2. Fired triggers / high-severity alerts on core tickers
 * 3. Core watchlist tickers moving `>= 4%` in 1D (emerald `pos` for bullish surge, rose `red` for drop)
 * 4. Core `ticker_catalyst` alerts colored by `alert.sentiment`
 *
 * Header icon & count badge turn rose (`text-neg`) ONLY when a `red` item exists;
 * `text-warn` when warn-only; `text-pos` when pos-only or all-clear.
 */
export function WatchlistSymbolAlertsPanel({
  alerts,
  overview = [],
  pendingDossierReviews = [],
}: {
  alerts: readonly RadarWatchlistAlert[]
  overview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
}) {
  const { openQuickFact } = useQuickFact()

  const urgentItems = useMemo<UrgentExceptionItem[]>(() => {
    const items: UrgentExceptionItem[] = []
    const coreOverviewBySym = new Map<string, RadarWatchlistOverviewItemModel>()
    for (const ov of overview) {
      const sym = ov.symbol.trim().toUpperCase()
      if (!sym) continue
      if (isCoreBucket(ov.list_bucket)) {
        coreOverviewBySym.set(sym, ov)
      }
    }

    // 1. Pending Dossier Reviews
    for (const rev of pendingDossierReviews) {
      const sym = rev.symbol.trim().toUpperCase()
      if (!sym) continue
      const deltaText =
        isNum(rev.old_base_target) && isNum(rev.new_base_target)
          ? `$${rev.old_base_target.toFixed(1)} → $${rev.new_base_target.toFixed(1)}`
          : (rev.trigger_reason ?? '增量重估待人工复核')
      items.push({
        id: `dossier-${sym}-v${rev.version}`,
        severity: 'red',
        category: 'dossier',
        symbol: sym,
        badge: '待审研报',
        title: `${sym} v${rev.version} 估值档案待审`,
        detail: deltaText,
        to: '/portfolio?tab=dossiers',
      })
    }

    // 2. Fired Triggers / High-Severity Alerts, Earnings Windows & Core Ticker Catalysts (strictly core tickers; zero `watch` pollution)
    const triggeredSyms = new Set<string>()
    const earningsSeen = new Set<string>()
    alerts.forEach((alert, idx) => {
      const sym = alert.symbol.trim().toUpperCase()
      if (!sym) return
      if (!isCoreBucket(alert.list_bucket)) return

      if (alert.kind === 'earnings_soon') {
        const meta = classifyEarningsWindow(alert.metric_value)
        if (!meta || earningsSeen.has(sym)) return
        earningsSeen.add(sym)
        items.push({
          id: `earnings-${sym}-${idx}`,
          severity: meta.alertSeverity,
          category: 'earnings',
          symbol: sym,
          badge: meta.label,
          title: alert.title,
          detail: alert.detail || undefined,
          to: alert.list_bucket === 'plan' ? '/portfolio?tab=plan' : '/portfolio',
        })
        return
      }

      if (alert.kind === 'ticker_catalyst') {
        items.push({
          id: `catalyst-${sym}-${idx}-${alert.title.slice(0, 16)}`,
          severity: resolveCatalystSeverity(alert),
          category: 'ticker_catalyst',
          symbol: sym,
          badge: formatAlertKindLabel(alert.kind),
          title: alert.title,
          detail: alert.detail || undefined,
          to: alert.list_bucket === 'plan' ? '/portfolio?tab=plan' : '/portfolio',
        })
        return
      }

      const isUrgentAlert = alert.kind === 'trigger_hit' || alert.severity === 'high'
      if (!isUrgentAlert) return
      if (alert.kind === 'trigger_hit') triggeredSyms.add(sym)
      items.push({
        id: `alert-${sym}-${alert.kind}-${idx}-${alert.title.slice(0, 16)}`,
        severity: 'red',
        category: 'trigger',
        symbol: sym,
        badge: formatAlertKindLabel(alert.kind),
        title: `${sym} · ${alert.title}`,
        detail: alert.detail || undefined,
        to: '/portfolio?tab=triggers',
      })
    })

    // Also include core earnings countdowns aligned with backend (<=7d warn, 8..14d info)
    for (const [sym, ov] of coreOverviewBySym.entries()) {
      if (earningsSeen.has(sym)) continue
      const meta = classifyEarningsWindow(ov.earnings_countdown_days)
      if (!meta) continue
      earningsSeen.add(sym)
      items.push({
        id: `ov-earnings-${sym}`,
        severity: meta.alertSeverity,
        category: 'earnings',
        symbol: sym,
        badge: meta.label,
        title: `${sym} 距财报窗口`,
        detail: ov.list_bucket === 'portfolio' ? '核心观察' : '待买计划',
        to: ov.list_bucket === 'plan' ? '/portfolio?tab=plan' : '/portfolio',
      })
    }

    // Also include fired_trigger_count > 0 from overview/holdings if not already represented by a trigger_hit alert
    for (const [sym, ov] of coreOverviewBySym.entries()) {
      if (ov.fired_trigger_count > 0 && !triggeredSyms.has(sym)) {
        triggeredSyms.add(sym)
        items.push({
          id: `ov-fired-${sym}`,
          severity: 'red',
          category: 'trigger',
          symbol: sym,
          badge: '条件触发',
          title: `${sym} 已触发 ${ov.fired_trigger_count} 项监控条件`,
          to: '/portfolio?tab=triggers',
        })
      }
    }

    // 3. Core Portfolio / Plan tickers moving >= 4% (1D): bullish surge -> pos, bearish drop -> red
    const moveSeen = new Set<string>()
    for (const [sym, ov] of coreOverviewBySym.entries()) {
      const ret1d = isNum(ov.ret_1d_pct) ? ov.ret_1d_pct : null
      if (!isNum(ret1d) || Math.abs(ret1d) < BIG_MOVE_THRESHOLD_PCT || moveSeen.has(sym)) continue
      moveSeen.add(sym)
      const dir = ret1d >= 0 ? '+' : ''
      items.push({
        id: `move-${sym}`,
        severity: ret1d <= -BIG_MOVE_THRESHOLD_PCT ? 'red' : 'pos',
        category: 'move',
        symbol: sym,
        badge: `单日异动 ${dir}${ret1d.toFixed(1)}%`,
        title: `${sym} 今日波动超 ${BIG_MOVE_THRESHOLD_PCT.toFixed(0)}%`,
        detail: ov.list_bucket === 'portfolio' ? '核心观察' : '待买计划',
        to: ov.list_bucket === 'plan' ? '/portfolio?tab=plan' : '/portfolio',
      })
    }

    // Stable severity ordering so red alerts always lead ahead of warn/pos within the 6-item cap.
    return items
      .map((item, order) => ({ item, order }))
      .sort((a, b) => SEVERITY_RANK[a.item.severity] - SEVERITY_RANK[b.item.severity] || a.order - b.order)
      .map(({ item }) => item)
  }, [alerts, overview, pendingDossierReviews])

  const hasRed = urgentItems.some((i) => i.severity === 'red')
  const hasWarn = urgentItems.some((i) => i.severity === 'warn')
  const hasInfo = urgentItems.some((i) => i.severity === 'info')
  const headerToneClass = hasRed ? 'text-neg' : hasWarn ? 'text-warn' : hasInfo ? 'text-info' : 'text-pos'

  return (
    <DraggableContextBlock
      moduleId="radar:watchlist-alerts"
      kind="watchlist_alerts"
      title="今日自选与行动"
      route="/radar"
      symbols={urgentItems.map((i) => i.symbol).filter((s): s is string => Boolean(s)).slice(0, 10)}
      compact
      getContext={() => ({
        count: urgentItems.length,
        has_red: hasRed,
        has_warn: hasWarn,
        top_items: urgentItems
          .slice(0, 3)
          .map((i) => `${i.symbol ?? ''} ${i.badge}`.trim())
          .join(' | '),
      })}
    >
    <div
      aria-label="今日自选与行动"
      data-testid="today-exception-action-strip"
      className="flex flex-col gap-2.5"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="inline-flex items-center gap-1.5 text-xs font-medium uppercase tracking-[0.08em] text-muted">
          <BellRing
            data-testid="watchlist-action-bell"
            className={cn('h-3.5 w-3.5', headerToneClass)}
            aria-hidden="true"
          />
          <span>今日自选与行动</span>
          {urgentItems.length > 0 && (
            <span
              data-testid="watchlist-action-count"
              className={cn('font-mono', headerToneClass)}
            >
              ({urgentItems.length})
            </span>
          )}
        </h3>
        <Link
          to="/portfolio"
          className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary"
        >
          <span>进入自选与提醒</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      {urgentItems.length === 0 ? (
        <div
          data-testid="today-exceptions-all-clear"
          className="tb-porcelain flex items-center gap-2.5 px-3.5 py-3 text-xs text-pos"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0 text-pos" aria-hidden="true" />
          <span className="font-medium">今日核心自选、触发条件与待审队列均无异常</span>
        </div>
      ) : (
        <ul
          className="tb-porcelain divide-y divide-border overflow-hidden"
          data-testid="today-exceptions-list"
        >
          {urgentItems.slice(0, 6).map((item) => (
            <li
              key={item.id}
              data-severity={item.severity}
              data-category={item.category}
              className={cn(
                'flex items-center justify-between gap-3 border-l-2 py-2.5 pl-3 pr-3 text-xs transition-colors hover:bg-hover/65',
                item.severity === 'red'
                  ? 'border-l-neg'
                  : item.severity === 'pos'
                    ? 'border-l-pos'
                    : item.severity === 'info'
                      ? 'border-l-info'
                      : 'border-l-warn',
              )}
            >
              <div className="flex min-w-0 flex-1 items-center gap-2.5">
                <StatusGem tone={severityToGemTone(item.severity)} />
                <div className="flex min-w-0 flex-1 items-baseline gap-2">
                  {item.symbol ? (
                    <button
                      type="button"
                      onClick={() => openQuickFact(item.symbol!)}
                      aria-label={`打开 ${item.symbol} 标的速览`}
                      className="shrink-0 font-mono font-semibold text-primary transition-colors hover:text-info"
                    >
                      {item.symbol}
                    </button>
                  ) : null}
                  <div className="min-w-0 flex-1 truncate">
                    <span
                      className={cn(
                        'mr-1.5 font-medium',
                        item.severity === 'red'
                          ? 'text-neg'
                          : item.severity === 'pos'
                            ? 'text-pos'
                            : item.severity === 'info'
                              ? 'text-info'
                              : 'text-warn',
                      )}
                    >
                      {item.badge}
                    </span>
                    <span className="text-secondary" title={item.title}>
                      {item.symbol ? stripLeadingSymbol(item.title, item.symbol) : item.title}
                    </span>
                    {item.detail && <span className="ml-1.5 text-muted">· {item.detail}</span>}
                  </div>
                </div>
              </div>

              {item.to && (
                <Link
                  to={item.to}
                  className="shrink-0 whitespace-nowrap text-xs font-medium text-info transition-colors hover:text-primary hover:underline"
                >
                  处理 →
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
    </DraggableContextBlock>
  )
}
