import { AlertTriangle, ArrowRight, BellRing, CheckCircle2, FileCheck2, Radio, TrendingDown, TrendingUp } from 'lucide-react'
import { useMemo } from 'react'
import { Link } from 'react-router'
import type { SidecarPortfolioSummary } from '@/api/sidecar'
import { StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import {
  formatAlertKindLabel,
  type QuickFactPendingDossierReviewModel,
  type RadarWatchlistAlert,
  type RadarWatchlistOverviewItemModel,
} from './radarContracts'

type UrgentExceptionItem = {
  id: string
  severity: 'red' | 'warn'
  category: 'dossier' | 'trigger' | 'move' | 'strategy' | 'event'
  symbol?: string
  badge: string
  title: string
  detail?: string
  to?: string
}

const BIG_MOVE_THRESHOLD_PCT = 4.0

function isCoreBucket(raw: string | null | undefined): boolean {
  const b = (raw ?? '').trim().toLowerCase()
  return b === 'portfolio' || b === 'plan'
}

/**
 * Compact Red-Light Exception Action Strip for Tab 1 (`/radar`) Right Column:
 * ONLY surfaces urgent actionable items:
 * 1. Pending dossiers (`待审研报`)
 * 2. Fired triggers / high-severity alerts on core (`portfolio` / `plan` / `holdings_overlay`) tickers (strictly excludes `watch`)
 * 3. Core holdings / core tickers moving `>= 4%` in 1D
 * 4. Active promoted strategies (`promotedStrategiesCount > 0`)
 * 5. Active historical event triggers (`activeEventsCount > 0`)
 *
 * When zero urgent exceptions exist, renders ONE clean frosted all-clear strip + `进入持仓与自选 →` link.
 * NEVER renders dead-end `巡检待审估值档案` buttons when `pendingDossierReviews.length === 0`.
 */
export function WatchlistSymbolAlertsPanel({
  alerts,
  overview = [],
  pendingDossierReviews = [],
  portfolio = null,
  promotedStrategiesCount = 0,
  activeEventsCount = 0,
}: {
  alerts: readonly RadarWatchlistAlert[]
  overview?: readonly RadarWatchlistOverviewItemModel[]
  pendingDossierReviews?: readonly QuickFactPendingDossierReviewModel[]
  portfolio?: SidecarPortfolioSummary | null
  promotedStrategiesCount?: number
  activeEventsCount?: number
}) {
  const { openQuickFact } = useQuickFact()

  const urgentItems = useMemo<UrgentExceptionItem[]>(() => {
    const items: UrgentExceptionItem[] = []
    const holdingSymbols = new Set<string>()
    const holdingMoveBySym = new Map<string, number>()

    if (portfolio?.active) {
      for (const pos of portfolio.positions ?? []) {
        const sym = typeof pos.ticker === 'string' ? pos.ticker.trim().toUpperCase() : ''
        if (!sym) continue
        holdingSymbols.add(sym)
        if (isNum(pos.ret_1d_pct)) {
          holdingMoveBySym.set(sym, pos.ret_1d_pct)
        }
      }
    }

    const coreOverviewBySym = new Map<string, RadarWatchlistOverviewItemModel>()
    for (const ov of overview) {
      const sym = ov.symbol.trim().toUpperCase()
      if (!sym) continue
      if (holdingSymbols.has(sym) || isCoreBucket(ov.list_bucket)) {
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

    // 2. Fired Triggers / High-Severity Alerts (strictly core tickers; zero `watch` pollution)
    const triggeredSyms = new Set<string>()
    for (const alert of alerts) {
      const sym = alert.symbol.trim().toUpperCase()
      if (!sym) continue
      if (!holdingSymbols.has(sym) && !isCoreBucket(alert.list_bucket)) continue
      const isUrgentAlert =
        alert.kind === 'trigger_hit' || alert.severity === 'high'
      if (!isUrgentAlert) continue
      triggeredSyms.add(sym)
      items.push({
        id: `alert-${sym}-${alert.kind}-${alert.title.slice(0, 16)}`,
        severity: 'red',
        category: 'trigger',
        symbol: sym,
        badge: formatAlertKindLabel(alert.kind),
        title: `${sym} · ${alert.title}`,
        detail: alert.detail || undefined,
        to: '/portfolio?tab=triggers',
      })
    }

    // Also include fired_trigger_count > 0 from overview/holdings if not already represented by alert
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

    // 3. Core Holdings / Portfolio / Plan moving >= 4% (1D)
    const moveSeen = new Set<string>()
    for (const sym of new Set([...holdingSymbols, ...coreOverviewBySym.keys()])) {
      const ov = coreOverviewBySym.get(sym)
      const ret1d = isNum(ov?.ret_1d_pct) ? ov.ret_1d_pct : holdingMoveBySym.get(sym)
      if (!isNum(ret1d) || Math.abs(ret1d) < BIG_MOVE_THRESHOLD_PCT || moveSeen.has(sym)) continue
      moveSeen.add(sym)
      const dir = ret1d >= 0 ? '+' : ''
      items.push({
        id: `move-${sym}`,
        severity: ret1d <= -BIG_MOVE_THRESHOLD_PCT ? 'red' : 'warn',
        category: 'move',
        symbol: sym,
        badge: `单日异动 ${dir}${ret1d.toFixed(1)}%`,
        title: `${sym} 今日波动超 ${BIG_MOVE_THRESHOLD_PCT.toFixed(0)}%`,
        detail: holdingSymbols.has(sym) ? '核心持仓' : '核心自选',
        to: '/portfolio',
      })
    }

    // 4. Active Promoted Strategies
    if (promotedStrategiesCount > 0) {
      items.push({
        id: 'promoted-strategies-active',
        severity: 'warn',
        category: 'strategy',
        badge: '已上线策略',
        title: `${promotedStrategiesCount} 项已上线策略实时信号生效`,
        to: '/quant?tab=strategies',
      })
    }

    // 5. Active Historical Event Triggers
    if (activeEventsCount > 0) {
      items.push({
        id: 'historical-events-active',
        severity: 'warn',
        category: 'event',
        badge: '历史特征触发',
        title: `${activeEventsCount} 项历史风险/低位特征近期触发`,
        detail: '仅统计参考',
        to: '/quant?tab=events',
      })
    }

    return items
  }, [activeEventsCount, alerts, overview, pendingDossierReviews, portfolio, promotedStrategiesCount])

  return (
    <div
      aria-label="今日红灯异常行动条"
      data-testid="today-exception-action-strip"
      className="flex flex-col gap-2.5"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="inline-flex items-center gap-1.5 text-xs font-medium tracking-[0.06em] text-muted">
          <BellRing className={cn('h-3.5 w-3.5', urgentItems.length > 0 ? 'text-neg' : 'text-pos')} aria-hidden="true" />
          <span>今日红灯异常行动条</span>
          {urgentItems.length > 0 && (
            <span className="font-mono text-neg">({urgentItems.length})</span>
          )}
        </h3>
        <Link
          to="/portfolio"
          className="inline-flex items-center gap-1 text-xs font-medium text-info transition-colors hover:text-primary"
        >
          <span>进入持仓与自选</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      {urgentItems.length === 0 ? (
        <div
          data-testid="today-exceptions-all-clear"
          className="tb-plate-hairline flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs"
        >
          <span className="inline-flex items-center gap-2 text-secondary">
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-pos" aria-hidden="true" />
            <span>今日核心持仓、触发条件与待审队列均无红灯异常</span>
          </span>
          <Link
            to="/portfolio"
            className="inline-flex shrink-0 items-center gap-1 font-medium text-info hover:underline"
          >
            <span>查看完整持仓与计划</span>
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      ) : (
        <ul className="flex flex-col gap-2" data-testid="today-exceptions-list">
          {urgentItems.slice(0, 6).map((item) => (
            <li
              key={item.id}
              className={cn(
                'tb-plate-hairline flex items-center justify-between gap-2.5 border-l-2 px-3 py-2 text-xs',
                item.severity === 'red' ? 'border-l-rose-400/80' : 'border-l-amber-300/80',
              )}
            >
              <div className="flex min-w-0 flex-1 items-center gap-2">
                {item.category === 'dossier' ? (
                  <FileCheck2 className="h-3.5 w-3.5 shrink-0 text-info" aria-hidden="true" />
                ) : item.category === 'move' ? (
                  item.severity === 'red' ? (
                    <TrendingDown className="h-3.5 w-3.5 shrink-0 text-neg" aria-hidden="true" />
                  ) : (
                    <TrendingUp className="h-3.5 w-3.5 shrink-0 text-pos" aria-hidden="true" />
                  )
                ) : item.category === 'strategy' || item.category === 'event' ? (
                  <Radio className="h-3.5 w-3.5 shrink-0 text-warn" aria-hidden="true" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-neg" aria-hidden="true" />
                )}

                <StatusBadge tone={item.severity === 'red' ? 'neg' : 'warn'} className="shrink-0">
                  {item.badge}
                </StatusBadge>

                <div className="min-w-0 flex-1 truncate">
                  {item.symbol ? (
                    <button
                      type="button"
                      onClick={() => openQuickFact(item.symbol!)}
                      aria-label={`打开 ${item.symbol} 标的速览`}
                      className="mr-1.5 font-mono font-semibold text-info hover:underline"
                    >
                      {item.symbol}
                    </button>
                  ) : null}
                  <span className="font-medium text-primary" title={item.title}>
                    {item.symbol ? item.title.replace(`${item.symbol} · `, '').replace(`${item.symbol} `, '') : item.title}
                  </span>
                  {item.detail && <span className="ml-1.5 text-muted">· {item.detail}</span>}
                </div>
              </div>

              {item.to && (
                <Link
                  to={item.to}
                  className="shrink-0 text-xs font-medium text-info hover:underline"
                >
                  处理 →
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
