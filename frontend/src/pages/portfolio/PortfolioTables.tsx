import {
  BellRing,
  CalendarClock,
  Eye,
  FileText,
  Newspaper,
  Pause,
  Play,
  SlidersHorizontal,
  Trash2,
} from 'lucide-react'
import { type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode, useCallback, useMemo, useRef, useState } from 'react'
import {
  proposeSidecarAction,
  type SidecarActionProposal,
  SidecarApiError,
} from '@/api/sidecar'
import { type AiActionCardResolution, AiActionConfirmCard } from '@/components/AiActionConfirmCard'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { DraggableContextBlock } from '@/components/ModuleCard'
import { SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import {
  classifyEarningsWindow,
  WATCHLIST_BUCKET_LABELS,
  type WatchlistBucket,
} from '@/lib/watchlistLabels'
import { isNum } from '@/pages/market/marketFormat'
import {
  formatTriggerRule,
  type PortfolioRowTier,
  type PortfolioTriggerRow,
  type PortfolioWorkbenchRow,
} from './portfolioData'
import { TriggerComposerCard } from './TriggerComposerCard'

type SortKey = 'priority' | 'symbol' | 'ret1d' | 'ret1m' | 'valuation'
type SortDir = 'asc' | 'desc'

const TIER_RANK: Record<PortfolioRowTier, number> = { red: 0, yellow: 1, green: 2 }
const DMA_SCALE_CAP_PCT = 30
const DD_52W_SCALE_CAP_PCT = 40

function fmtPrice(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`
}

function fmtSignedPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtMultiple(rule: string | null | undefined, val: number | null | undefined): string {
  if (!isNum(val)) return '—'
  const digits = rule === 'PB' || rule === 'EV/Sales' ? 2 : 1
  const label = rule === 'PE' ? 'P/E' : rule === 'EV/Sales' ? 'EV/S' : rule
  return `${label ? `${label} ` : ''}${val.toFixed(digits)}x`
}

function resolveNonValuationHint(row: PortfolioWorkbenchRow): string {
  if (row.kind === 'etf') return 'ETF · 看趋势不做个股估值'
  const reason = row.val_lite?.na_reason?.trim() ?? ''
  if (reason.includes('20-F') || reason.includes('IFRS') || reason.includes('ADR')) {
    return '外币 ADR 暂缺财报'
  }
  if (reason) return reason
  if (row.val_lite?.status === 'ok') return '历史不足 5 年分位'
  return '暂缺 5 年估值分位'
}

function getExtraSignalBadges(row: PortfolioWorkbenchRow): Array<{ key: string; tone: 'warn' | 'neg'; label: string }> {
  const badges: Array<{ key: string; tone: 'warn' | 'neg'; label: string }> = []
  if (isNum(row.ret_1d_pct) && Math.abs(row.ret_1d_pct) >= 4.0) {
    badges.push({ key: 'big-move', tone: 'neg', label: `波动 ${fmtSignedPct(row.ret_1d_pct, 1)}` })
  }
  if (isNum(row.primary_pct_5y) && row.primary_pct_5y <= 20) {
    badges.push({ key: 'val-low', tone: 'warn', label: `5Y 低位 P${Math.round(row.primary_pct_5y)}` })
  } else if (isNum(row.primary_pct_5y) && row.primary_pct_5y >= 85) {
    badges.push({ key: 'val-high', tone: 'warn', label: `5Y 高位 P${Math.round(row.primary_pct_5y)}` })
  }
  const otherAlert = row.alerts.find(
    (a) =>
      a.kind !== 'trigger_hit' &&
      a.kind !== 'ticker_catalyst' &&
      a.kind !== 'valuation_extreme_low' &&
      a.kind !== 'valuation_extreme_high' &&
      a.kind !== 'earnings_soon',
  )
  if (otherAlert && otherAlert.title.trim()) {
    badges.push({
      key: `alert-${otherAlert.kind}`,
      tone: otherAlert.severity === 'high' ? 'neg' : 'warn',
      label: otherAlert.title.trim(),
    })
  }
  return badges
}

function hasActiveWarningSignal(row: PortfolioWorkbenchRow): boolean {
  return (
    row.fired_trigger_count > 0 ||
    classifyEarningsWindow(row.earnings_countdown_days) !== null ||
    row.has_pending_dossier ||
    row.catalysts.length > 0 ||
    getExtraSignalBadges(row).length > 0
  )
}

function tierRailClass(tier: PortfolioRowTier, hasSignal = true): string {
  if (!hasSignal) return 'border-l-pos/60'
  if (tier === 'red') return 'border-l-neg/85'
  if (tier === 'yellow') return 'border-l-warn/75'
  return 'border-l-pos/60'
}

function tierAccentVar(tier: PortfolioRowTier): string {
  if (tier === 'red') return 'var(--tb-neg)'
  if (tier === 'yellow') return 'var(--tb-warn)'
  return 'var(--tb-pos)'
}

function handleRowPointerMove(event: PointerEvent<HTMLTableRowElement>) {
  const rect = event.currentTarget.getBoundingClientRect()
  event.currentTarget.style.setProperty('--rx', `${(event.clientX - rect.left).toFixed(1)}px`)
}

function handleRowKeyDown(event: KeyboardEvent<HTMLTableRowElement>, onActivate: () => void) {
  if (event.target !== event.currentTarget) return
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault()
    onActivate()
  }
}

/**
 * Sleek satin champagne gradient percentile rail with a pearl marker dot (`bg-primary`).
 */
function FiveYearPercentileBar({ pct }: { pct: number }) {
  const clamped = Math.max(0, Math.min(100, pct))
  const labelColor = clamped <= 25 ? 'text-pos' : clamped >= 80 ? 'text-neg' : 'text-warn'
  return (
    <div className="inline-flex items-center gap-2.5 tabular-nums">
      <div
        aria-hidden="true"
        data-testid="five-year-pct-bar"
        className="relative h-1.5 w-20 rounded-full bg-slate-900/[0.08]"
      >
        <div
          className="h-full rounded-full bg-gradient-to-r from-warn/30 via-warn/65 to-warn"
          style={{ width: `${Math.max(6, clamped)}%` }}
        />
        <span
          className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-primary ring-2 ring-surface"
          style={{ left: `${clamped}%` }}
        />
      </div>
      <span className={cn('font-mono text-xs font-medium', labelColor)}>P{Math.round(clamped)}</span>
    </div>
  )
}

/**
 * Centered bidirectional 200DMA mini-track:
 * - Warm champagne `0%` centerline tick (`bg-warn/80`)
 * - Jade bar expanding right for `pct >= 0`
 * - Rose bar expanding left for `pct < 0`
 */
function Bidirectional200DmaTrack({ pct }: { pct: number }) {
  const isPositive = pct >= 0
  const halfWidthPct = Math.min(50, (Math.abs(pct) / DMA_SCALE_CAP_PCT) * 50)
  const barWidth = pct === 0 ? 0 : Math.max(3, halfWidthPct)
  return (
    <div
      aria-hidden="true"
      data-testid="dma-200-mini-track"
      className="relative h-1.5 w-20 shrink-0 rounded-full bg-slate-900/[0.08]"
    >
      {barWidth > 0 && (
        <span
          className={cn(
            'absolute top-0 bottom-0 rounded-full',
            isPositive ? 'bg-pos/85' : 'bg-neg/85',
          )}
          style={
            isPositive
              ? { left: '50%', width: `${barWidth}%` }
              : { left: `${50 - barWidth}%`, width: `${barWidth}%` }
          }
        />
      )}
      <span className="pointer-events-none absolute -top-0.5 -bottom-0.5 left-1/2 w-[1.5px] -translate-x-1/2 rounded-full bg-warn/80" />
    </div>
  )
}

/**
 * Restrained right-anchored drawdown bar representing pullback from 52-week high.
 */
function Drawdown52WTrack({ pct }: { pct: number }) {
  const depth = Math.max(0, Math.min(100, (Math.abs(pct) / DD_52W_SCALE_CAP_PCT) * 100))
  return (
    <div
      aria-hidden="true"
      data-testid="dd-52w-mini-track"
      className="relative h-1 w-20 shrink-0 overflow-hidden rounded-full bg-slate-900/[0.07]"
    >
      {depth > 0 && (
        <span
          className="absolute top-0 right-0 bottom-0 rounded-full bg-neg/55"
          style={{ width: `${Math.max(4, depth)}%` }}
        />
      )}
    </div>
  )
}

type EditorialTableColumn<T> = {
  id: string
  header: ReactNode
  align?: 'left' | 'right'
  numeric?: boolean
  headerClassName?: string
  cellClassName?: string
  render: (row: T) => ReactNode
}

function EditorialCardTable<T>({
  ariaLabel,
  columns,
  rows,
  getRowKey,
  getRowTierRail,
  getRowAccent,
  getRowTierLabel,
  onRowClick,
  emptyMessage,
}: {
  ariaLabel: string
  columns: readonly EditorialTableColumn<T>[]
  rows: readonly T[]
  getRowKey: (row: T) => string
  getRowTierRail: (row: T) => string
  getRowAccent: (row: T) => string
  getRowTierLabel: (row: T) => string
  onRowClick: (row: T) => void
  emptyMessage: string
}) {
  return (
    <div className="tb-porcelain w-full overflow-x-auto">
      <table aria-label={ariaLabel} className="w-full border-collapse text-table tabular-nums">
        <thead className="sticky top-0 z-10 bg-elevated text-xs text-muted">
          <tr className="border-b border-border">
            {columns.map((col, idx) => {
              const isRight = col.align === 'right' || (col.align === undefined && col.numeric)
              return (
                <th
                  key={col.id}
                  scope="col"
                  className={cn(
                    'h-10 px-3.5 font-medium uppercase tracking-[0.06em] whitespace-nowrap',
                    idx === 0 && 'pl-4',
                    idx === columns.length - 1 && 'pr-4',
                    isRight ? 'text-right' : 'text-left',
                    col.headerClassName,
                  )}
                >
                  {col.header}
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={columns.length} className="px-4 py-10 text-center text-xs text-muted">
                {emptyMessage}
              </td>
            </tr>
          ) : (
            rows.map((row) => {
              const key = getRowKey(row)
              const activate = () => onRowClick(row)
              return (
                <tr
                  key={key}
                  tabIndex={0}
                  data-row-tier={getRowTierLabel(row)}
                  onClick={activate}
                  onKeyDown={(e) => handleRowKeyDown(e, activate)}
                  onPointerMove={handleRowPointerMove}
                  style={{ '--row-accent': getRowAccent(row) } as CSSProperties}
                  className="tb-editorial-row group cursor-pointer border-b border-border last:border-b-0 transition-colors hover:bg-hover/70 focus-visible:bg-hover focus-visible:outline-none"
                >
                  {columns.map((col, idx) => {
                    const isRight = col.align === 'right' || (col.align === undefined && col.numeric)
                    return (
                      <td
                        key={col.id}
                        className={cn(
                          'px-3.5 py-3.5 align-middle',
                          idx === 0 && cn('border-l-2 pl-4', getRowTierRail(row)),
                          idx === columns.length - 1 && 'pr-4',
                          isRight ? 'text-right' : 'text-left',
                          col.numeric && 'font-mono tabular-nums',
                          col.cellClassName,
                        )}
                      >
                        {col.render(row)}
                      </td>
                    )
                  })}
                </tr>
              )
            })
          )}
        </tbody>
      </table>
    </div>
  )
}

function compareNullableNum(a: number | null, b: number | null, dir: SortDir): number {
  const aValid = isNum(a)
  const bValid = isNum(b)
  if (!aValid && !bValid) return 0
  if (!aValid) return 1
  if (!bValid) return -1
  return dir === 'desc' ? b - a : a - b
}

/**
 * Airy Brushed-Graphite Card-Row Table for `/portfolio` (`当前持仓`, `本周待买计划` & `观察列表`):
 * - Preserves semantic `<table>`/`<thead>`/`<tbody>`/`<tr>`/`<td>` and all accessible names.
 * - Calm green holdings are ALWAYS visible by default (never hidden behind a collapsed toggle).
 * - Default sort pins Red/Yellow alerts at top, followed by symbol asc.
 * - Inline 5Y champagne percentile bar + bidirectional 200DMA mini-track surface structure at a glance.
 * - Full row clickable + Enter/Space keyboard accessible to open `标的速览` (`useQuickFact().openQuickFact`).
 */
export function PortfolioInstrumentTable({
  rows,
  mode,
  emptyMessage,
  bare = false,
  onMoveRow,
  onRemoveRow,
  rowActionBusyKey = null,
}: {
  rows: readonly PortfolioWorkbenchRow[]
  mode: 'holdings' | 'plan' | 'watch'
  emptyMessage: string
  bare?: boolean
  onMoveRow?: (row: PortfolioWorkbenchRow, targetBucket: WatchlistBucket) => void
  onRemoveRow?: (row: PortfolioWorkbenchRow) => void
  rowActionBusyKey?: string | null
}) {
  const { openQuickFact } = useQuickFact()
  const [sortKey, setSortKey] = useState<SortKey>('priority')
  const [sortDir, setSortDir] = useState<SortDir>('desc')

  const toggleSort = useCallback(
    (key: SortKey) => {
      if (sortKey === key) {
        if (key === 'priority') return
        setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'))
      } else {
        setSortKey(key)
        setSortDir(key === 'symbol' ? 'asc' : 'desc')
      }
    },
    [sortKey],
  )

  const sortedRows = useMemo(() => {
    const copy = [...rows]
    copy.sort((a, b) => {
      if (sortKey === 'priority') {
        return TIER_RANK[a.tier] - TIER_RANK[b.tier] || a.symbol.localeCompare(b.symbol)
      }
      if (sortKey === 'symbol') {
        const cmp = a.symbol.localeCompare(b.symbol)
        return sortDir === 'asc' ? cmp : -cmp
      }
      if (sortKey === 'ret1d') {
        return compareNullableNum(a.ret_1d_pct, b.ret_1d_pct, sortDir) || a.symbol.localeCompare(b.symbol)
      }
      if (sortKey === 'ret1m') {
        return compareNullableNum(a.ret_1m_pct, b.ret_1m_pct, sortDir) || a.symbol.localeCompare(b.symbol)
      }
      const aMetric = a.primary_pct_5y ?? a.ma200_dist_pct
      const bMetric = b.primary_pct_5y ?? b.ma200_dist_pct
      return compareNullableNum(aMetric, bMetric, sortDir) || a.symbol.localeCompare(b.symbol)
    })
    return copy
  }, [rows, sortDir, sortKey])

  const columns = useMemo<readonly EditorialTableColumn<PortfolioWorkbenchRow>[]>(() => {
    return [
      {
        id: 'symbol',
        header: (
          <SortHeader
            label="标的 & 徽章"
            align="left"
            active={sortKey === 'symbol'}
            direction={sortDir}
            onClick={() => toggleSort('symbol')}
          />
        ),
        render: (row) => (
          <div
            className="flex min-w-0 flex-col gap-1"
            aria-label={row.tier === 'red' ? '红灯异常' : row.tier === 'yellow' ? '黄灯关注' : '平稳'}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-table font-semibold tracking-tight text-primary">
                {row.symbol}
              </span>
              <StatusBadge tone={row.bucket === 'portfolio' ? 'info' : row.bucket === 'plan' ? 'warn' : 'neutral'}>
                {row.bucket === 'portfolio' ? '核心观察' : row.bucket === 'plan' ? '计划' : '观察'}
              </StatusBadge>
              {row.kind === 'etf' && <StatusBadge tone="violet">ETF</StatusBadge>}
            </div>
            <span className="max-w-[240px] truncate text-xs text-muted">
              {row.name ?? row.symbol}
            </span>
          </div>
        ),
      },
      {
        id: 'price',
        header: (
          <div className="inline-flex items-center justify-end gap-2">
            <SortHeader
              label="现价 / 1D"
              align="right"
              active={sortKey === 'ret1d'}
              direction={sortDir}
              onClick={() => toggleSort('ret1d')}
            />
            <span className="text-muted">/</span>
            <SortHeader
              label="1M"
              align="right"
              active={sortKey === 'ret1m'}
              direction={sortDir}
              onClick={() => toggleSort('ret1m')}
            />
          </div>
        ),
        numeric: true,
        render: (row) => (
          <div className="flex flex-col items-end gap-1 whitespace-nowrap font-mono tabular-nums">
            <span className="text-table font-semibold text-primary">{fmtPrice(row.price)}</span>
            <div className="flex items-center gap-2.5 whitespace-nowrap text-xs">
              <span
                className={cn(
                  'whitespace-nowrap font-medium',
                  !isNum(row.ret_1d_pct)
                    ? 'text-muted'
                    : row.ret_1d_pct >= 0
                      ? 'text-pos'
                      : 'text-neg',
                )}
              >
                1D {fmtSignedPct(row.ret_1d_pct, 1)}
              </span>
              <span
                className={cn(
                  'whitespace-nowrap',
                  !isNum(row.ret_1m_pct)
                    ? 'text-muted'
                    : row.ret_1m_pct >= 0
                      ? 'text-pos/80'
                      : 'text-neg/80',
                )}
              >
                1M {fmtSignedPct(row.ret_1m_pct, 1)}
              </span>
            </div>
          </div>
        ),
      },
      {
        id: 'valuation_or_tech',
        header: (
          <SortHeader
            label="5年估值分位 / 200日线"
            align="left"
            active={sortKey === 'valuation'}
            direction={sortDir}
            onClick={() => toggleSort('valuation')}
          />
        ),
        align: 'left',
        render: (row) => {
          const has5y = isNum(row.primary_pct_5y)
          const hasDma = isNum(row.ma200_dist_pct)
          const hasDd = isNum(row.dd_52w_pct)

          if (row.kind !== 'etf' && has5y) {
            return (
              <div className="flex flex-col gap-1.5">
                <div className="flex flex-wrap items-center gap-2.5">
                  <FiveYearPercentileBar pct={row.primary_pct_5y!} />
                  <span className="font-mono text-xs text-primary">
                    {fmtMultiple(row.primary_multiple_rule, row.primary_multiple_value)}
                  </span>
                </div>
                {hasDma && (
                  <div className="flex items-center gap-2.5 whitespace-nowrap font-mono text-xs tabular-nums">
                    <Bidirectional200DmaTrack pct={row.ma200_dist_pct!} />
                    <span className={row.ma200_dist_pct! >= 0 ? 'text-pos' : 'text-neg'}>
                      200DMA {fmtSignedPct(row.ma200_dist_pct, 1)}
                    </span>
                    {hasDd && (
                      <span className="text-muted">52W回撤 {row.dd_52w_pct!.toFixed(1)}%</span>
                    )}
                  </div>
                )}
                {!hasDma && hasDd && (
                  <div className="flex items-center gap-2.5 whitespace-nowrap font-mono text-xs tabular-nums">
                    <Drawdown52WTrack pct={row.dd_52w_pct!} />
                    <span className="text-muted">52W回撤 {row.dd_52w_pct!.toFixed(1)}%</span>
                  </div>
                )}
              </div>
            )
          }

          if (hasDma || hasDd) {
            return (
              <div className="flex flex-col gap-1.5 text-xs tabular-nums">
                <span
                  data-testid={`portfolio-na-hint-${row.symbol}`}
                  className={cn(
                    'whitespace-nowrap font-sans text-xs',
                    row.kind === 'etf' ? 'text-violet' : 'text-muted',
                  )}
                >
                  {resolveNonValuationHint(row)}
                </span>
                {hasDma && (
                  <div className="flex items-center gap-2.5 whitespace-nowrap font-mono">
                    <Bidirectional200DmaTrack pct={row.ma200_dist_pct!} />
                    <span className={row.ma200_dist_pct! >= 0 ? 'text-pos' : 'text-neg'}>
                      200DMA {fmtSignedPct(row.ma200_dist_pct, 1)}
                    </span>
                  </div>
                )}
                {hasDd && (
                  <div className="flex items-center gap-2.5 whitespace-nowrap font-mono">
                    <Drawdown52WTrack pct={row.dd_52w_pct!} />
                    <span className="text-muted">52W回撤 {row.dd_52w_pct!.toFixed(1)}%</span>
                  </div>
                )}
              </div>
            )
          }

          return (
            <span
              data-testid={`portfolio-na-hint-${row.symbol}`}
              className="text-xs text-muted"
            >
              {row.kind === 'etf' ? 'ETF · 看趋势不做个股估值' : '数据待同步'}
            </span>
          )
        },
      },
      {
        id: 'signals',
        header: '触发 / 财报 / 研报信号',
        align: 'left',
        render: (row) => {
          const earningsMeta = classifyEarningsWindow(row.earnings_countdown_days)
          const extraSignals = getExtraSignalBadges(row)
          const hasAnySignal =
            row.fired_trigger_count > 0 ||
            row.active_trigger_count > 0 ||
            earningsMeta !== null ||
            row.has_pending_dossier ||
            row.has_active_dossier ||
            row.catalysts.length > 0 ||
            extraSignals.length > 0
          return (
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              {row.fired_trigger_count > 0 && (
                <StatusBadge tone="neg">
                  <BellRing className="h-3 w-3" aria-hidden="true" />
                  <span>已触发 {row.fired_trigger_count}</span>
                </StatusBadge>
              )}
              {row.fired_trigger_count === 0 && row.active_trigger_count > 0 && (
                <StatusBadge tone="neutral">监控中 {row.active_trigger_count}</StatusBadge>
              )}
              {earningsMeta && (
                <StatusBadge tone={earningsMeta.tone}>
                  <CalendarClock className="h-3 w-3" aria-hidden="true" />
                  <span>{earningsMeta.label}</span>
                </StatusBadge>
              )}
              {row.has_pending_dossier ? (
                <StatusBadge tone="warn">研报待审</StatusBadge>
              ) : row.has_active_dossier ? (
                <StatusBadge tone="info">
                  <FileText className="h-3 w-3" aria-hidden="true" />
                  <span>已建档</span>
                </StatusBadge>
              ) : null}
              {extraSignals.map((sig) => (
                <StatusBadge key={sig.key} tone={sig.tone} title={sig.label}>
                  <span className="max-w-[180px] truncate">{sig.label}</span>
                </StatusBadge>
              ))}
              {row.catalysts.length > 0 && (
                <span
                  title={row.catalysts[0]!.title}
                  className="inline-flex max-w-[210px] items-center gap-1 truncate text-secondary"
                >
                  <Newspaper className="h-3 w-3 shrink-0 text-warn" aria-hidden="true" />
                  <span className="truncate">{row.catalysts[0]!.title}</span>
                </span>
              )}
              {!hasAnySignal && <span className="text-muted">平稳</span>}
            </div>
          )
        },
      },
      {
        id: 'actions',
        header: '操作',
        align: 'right',
        render: (row) => {
          const busyMove = rowActionBusyKey === `move-${row.symbol}`
          const busyRemove = rowActionBusyKey === `remove-${row.symbol}`
          const bucketTargets: WatchlistBucket[] = (['portfolio', 'plan', 'watch'] as const).filter(
            (b) => b !== row.bucket,
          )
          return (
            <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
              {onMoveRow && (
                <select
                  aria-label={`移动分组 ${row.symbol}`}
                  data-testid={`portfolio-row-move-${row.symbol}`}
                  value=""
                  disabled={busyMove || busyRemove}
                  onClick={(e) => e.stopPropagation()}
                  onKeyDown={(e) => e.stopPropagation()}
                  onChange={(e) => {
                    e.stopPropagation()
                    const next = e.target.value as WatchlistBucket | ''
                    if (next) onMoveRow(row, next)
                  }}
                  className="h-7 rounded-full border border-border bg-elevated px-2.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary focus:border-info focus:outline-none disabled:opacity-50"
                >
                  <option value="">{busyMove ? '移动中…' : '移动分组'}</option>
                  {bucketTargets.map((b) => (
                    <option key={b} value={b}>
                      → {WATCHLIST_BUCKET_LABELS[b]}
                    </option>
                  ))}
                </select>
              )}
              {onRemoveRow && (
                <button
                  type="button"
                  disabled={busyMove || busyRemove}
                  data-testid={`portfolio-row-remove-${row.symbol}`}
                  aria-label={`移除 ${row.symbol}`}
                  onClick={(e) => {
                    e.stopPropagation()
                    onRemoveRow(row)
                  }}
                  className="inline-flex h-7 items-center gap-1 rounded-full border border-neg/25 bg-neg/[0.06] px-2.5 text-xs font-medium text-neg transition-colors hover:border-neg/45 hover:bg-neg/[0.12] disabled:opacity-50"
                >
                  <Trash2 className="h-3 w-3" aria-hidden="true" />
                  <span>{busyRemove ? '生成中…' : '移除'}</span>
                </button>
              )}
              <button
                type="button"
                data-testid={`portfolio-row-quickfact-${row.symbol}`}
                aria-label={`查看 ${row.symbol} 档案/速览`}
                onClick={(e) => {
                  e.stopPropagation()
                  openQuickFact(row.symbol)
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full border border-border bg-elevated px-2.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary"
              >
                <Eye className="h-3.5 w-3.5 text-info" aria-hidden="true" />
                <span>档案/速览</span>
              </button>
            </div>
          )
        },
      },
    ]
  }, [onMoveRow, onRemoveRow, openQuickFact, rowActionBusyKey, sortDir, sortKey, toggleSort])

  return (
    <DraggableContextBlock
      moduleId={`portfolio:table:${mode}`}
      kind="portfolio_table"
      title={mode === 'holdings' ? '核心观察清单' : mode === 'plan' ? '本周待买计划列表' : '观察列表'}
      route="/portfolio"
      symbols={sortedRows.slice(0, 12).map((r) => r.symbol)}
      compact
      getContext={() => ({
        mode,
        count: sortedRows.length,
        red_count: sortedRows.filter((r) => r.tier === 'red').length,
        symbols: sortedRows
          .slice(0, 8)
          .map((r) => r.symbol)
          .join(','),
      })}
    >
    <div className={bare ? 'overflow-hidden' : 'tb-plate overflow-hidden p-1.5'}>
      <EditorialCardTable
        ariaLabel={mode === 'holdings' ? '核心观察清单' : mode === 'plan' ? '本周待买计划列表' : '观察列表'}
        columns={columns}
        rows={sortedRows}
        getRowKey={(row) => `${row.bucket}-${row.symbol}`}
        getRowTierRail={(row) => tierRailClass(row.tier, hasActiveWarningSignal(row))}
        getRowAccent={(row) => tierAccentVar(row.tier)}
        getRowTierLabel={(row) => row.tier}
        onRowClick={(row) => openQuickFact(row.symbol)}
        emptyMessage={emptyMessage}
      />
    </div>
    </DraggableContextBlock>
  )
}

function triggerTier(row: PortfolioTriggerRow): PortfolioRowTier {
  if (row.fired) return 'red'
  if (row.active) return 'green'
  return 'yellow'
}

/**
 * Condition Alert Management Workbench for `/portfolio` (`条件提醒 (K)`):
 * - Plain-Chinese observation-only explainer strip atop the tab.
 * - 0-LLM `TriggerComposerCard` for creating new threshold alerts with inline `<AiActionConfirmCard />`.
 * - 0-LLM row `暂停/启用` (`patch`) and `删除` (`delete`) proposals alongside `AI 编辑`.
 * - Full row click / Enter opens QuickFact; inner action pills stop propagation cleanly.
 */
export function PortfolioTriggersTable({
  triggers,
  isPending,
  availableSymbols = [],
}: {
  triggers: readonly PortfolioTriggerRow[]
  isPending: boolean
  availableSymbols?: readonly string[]
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()

  const [rowProposal, setRowProposal] = useState<SidecarActionProposal | null>(null)
  const [rowProposalError, setRowProposalError] = useState<string | null>(null)
  const [pendingRowActionKey, setPendingRowActionKey] = useState<string | null>(null)
  const rowReqSeqRef = useRef(0)

  const handleRowProposal = useCallback(
    async (
      row: PortfolioTriggerRow,
      kind: 'patch' | 'delete',
    ) => {
      const actionKey = `${kind}-${row.id}`
      const seq = rowReqSeqRef.current + 1
      rowReqSeqRef.current = seq
      setPendingRowActionKey(actionKey)
      setRowProposalError(null)
      setRowProposal(null)

      const args: Record<string, unknown> =
        kind === 'patch'
          ? {
              action: 'patch',
              trigger_id: row.id,
              symbol: row.symbol,
              active: !row.active,
            }
          : {
              action: 'delete',
              trigger_id: row.id,
              symbol: row.symbol,
            }

      try {
        const proposal = await proposeSidecarAction('propose_watchlist_trigger', args)
        if (rowReqSeqRef.current !== seq) return
        setRowProposal(proposal)
      } catch (err) {
        if (rowReqSeqRef.current !== seq) return
        const detail =
          err instanceof SidecarApiError
            ? err.detail
            : err instanceof Error
              ? err.message
              : '生成条件提醒操作提案失败'
        setRowProposalError(detail)
      } finally {
        if (rowReqSeqRef.current === seq) {
          setPendingRowActionKey(null)
        }
      }
    },
    [],
  )

  const handleRowProposalResolved = useCallback((update: AiActionCardResolution) => {
    setRowProposal((prev) => {
      if (!prev || prev.proposal_id !== update.proposalId) return prev
      if (update.status === 'cancelled' || update.status === 'expired') {
        return { ...prev, status: update.status as SidecarActionProposal['status'] }
      }
      if (update.status === 'confirmed' || update.status === 'job_succeeded') {
        return { ...prev, status: 'confirmed' }
      }
      return prev
    })
  }, [])

  const columns = useMemo<readonly EditorialTableColumn<PortfolioTriggerRow>[]>(
    () => [
      {
        id: 'symbol',
        header: '标的 & 分组',
        render: (row) => (
          <div className="flex flex-col gap-1">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  openQuickFact(row.symbol)
                }}
                aria-label={`打开 ${row.symbol} 标的速览`}
                className="font-mono text-table font-semibold tracking-tight text-primary transition-colors hover:text-info"
              >
                {row.symbol}
              </button>
              {row.bucket && (
                <StatusBadge tone={row.bucket === 'portfolio' ? 'info' : 'warn'}>
                  {row.bucket === 'portfolio' ? '核心观察' : '计划'}
                </StatusBadge>
              )}
            </div>
            {row.name && <span className="max-w-[180px] truncate text-xs text-muted">{row.name}</span>}
          </div>
        ),
      },
      {
        id: 'rule',
        header: '监控条件',
        render: (row) => (
          <span className="font-mono text-table font-medium text-primary">
            {formatTriggerRule(row.metric, row.op, row.value)}
          </span>
        ),
      },
      {
        id: 'status',
        header: '状态',
        render: (row) =>
          row.fired ? (
            <StatusBadge tone="neg">已触发</StatusBadge>
          ) : row.active ? (
            <StatusBadge tone="pos">监控中</StatusBadge>
          ) : (
            <StatusBadge tone="neutral">已暂停</StatusBadge>
          ),
      },
      {
        id: 'note',
        header: '备注说明',
        render: (row) => (
          <span className="block max-w-[240px] truncate text-xs text-secondary" title={row.note}>
            {row.note || '—'}
          </span>
        ),
      },
      {
        id: 'actions',
        header: '操作',
        align: 'right',
        render: (row) => {
          const patchBusy = pendingRowActionKey === `patch-${row.id}`
          const deleteBusy = pendingRowActionKey === `delete-${row.id}`
          return (
            <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
              <button
                type="button"
                disabled={patchBusy}
                data-testid={`trigger-toggle-btn-${row.id}`}
                onClick={(e) => {
                  e.stopPropagation()
                  void handleRowProposal(row, 'patch')
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full border border-border bg-elevated px-2.5 text-xs font-medium text-secondary transition-colors hover:border-border-strong hover:bg-hover hover:text-primary disabled:opacity-50"
              >
                {row.active ? (
                  <Pause className="h-3 w-3 text-warn" aria-hidden="true" />
                ) : (
                  <Play className="h-3 w-3 text-pos" aria-hidden="true" />
                )}
                <span>{patchBusy ? '生成中…' : row.active ? '暂停' : '启用'}</span>
              </button>
              <button
                type="button"
                disabled={deleteBusy}
                data-testid={`trigger-delete-btn-${row.id}`}
                onClick={(e) => {
                  e.stopPropagation()
                  void handleRowProposal(row, 'delete')
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full border border-neg/25 bg-neg/[0.06] px-2.5 text-xs font-medium text-neg transition-colors hover:border-neg/45 hover:bg-neg/[0.12] disabled:opacity-50"
              >
                <Trash2 className="h-3 w-3" aria-hidden="true" />
                <span>{deleteBusy ? '生成中…' : '删除'}</span>
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  openCopilot({
                    focusSymbol: row.symbol,
                    prompt: `/alert 请帮我调整或更新 ${row.symbol} 的条件提醒 #${row.id}（当前：${formatTriggerRule(row.metric, row.op, row.value)}）。`,
                  })
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full border border-warn/30 bg-warn/[0.08] px-2.5 text-xs font-medium text-primary transition-colors hover:border-warn/50 hover:bg-warn/[0.14]"
              >
                <SlidersHorizontal className="h-3.5 w-3.5 text-warn" aria-hidden="true" />
                <span>AI 编辑</span>
              </button>
            </div>
          )
        },
      },
    ],
    [handleRowProposal, openCopilot, openQuickFact, pendingRowActionKey],
  )

  return (
    <div className="flex flex-col gap-4">
      <div
        data-testid="triggers-explainer-strip"
        className="tb-porcelain flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs text-secondary"
      >
        <div className="flex items-center gap-2">
          <BellRing className="h-4 w-4 shrink-0 text-warn" aria-hidden="true" />
          <span>
            设定价格、估值分位、均线或财报倒计时阈值；系统随行情自动核对并在触发后推送至今日决策，仅作观察提醒，不执行下单。
          </span>
        </div>
        <button
          type="button"
          onClick={() =>
            openCopilot({
              prompt: '/alert 请基于我的核心观察与待买计划，为我新增或批量管理条件提醒。',
            })
          }
          className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-full border border-warn/30 bg-warn/[0.08] px-3 text-xs font-medium text-warn transition-colors hover:border-warn/50 hover:bg-warn/[0.14]"
        >
          <SlidersHorizontal className="h-3.5 w-3.5 text-current" aria-hidden="true" />
          <span>AI 批量配置</span>
        </button>
      </div>

      <TriggerComposerCard availableSymbols={availableSymbols} />

      {rowProposalError && (
        <div role="alert" className="tb-plate border-l-2 border-l-neg px-4 py-3 text-xs text-neg">
          条件提醒操作提案失败：{rowProposalError}
        </div>
      )}

      {rowProposal && (
        <div data-testid="trigger-row-confirm-slot" className="tb-plate p-3">
          <AiActionConfirmCard proposal={rowProposal} onResolved={handleRowProposalResolved} />
        </div>
      )}

      {isPending && triggers.length === 0 ? (
        <div className="tb-plate h-28 animate-pulse" />
      ) : (
        <DraggableContextBlock
          moduleId="portfolio:triggers-table"
          kind="watchlist_triggers"
          title="核心标的条件提醒"
          route="/portfolio?tab=triggers"
          symbols={triggers.slice(0, 12).map((t) => t.symbol)}
          compact
          getContext={() => ({
            total: triggers.length,
            fired: triggers.filter((t) => t.fired).length,
            active: triggers.filter((t) => t.active).length,
          })}
        >
        <div className="tb-plate overflow-hidden p-1.5">
          <EditorialCardTable
            ariaLabel="核心标的条件提醒管理表"
            columns={columns}
            rows={triggers}
            getRowKey={(row) => `${row.id}-${row.symbol}`}
            getRowTierRail={(row) => (row.fired ? 'border-l-neg/85' : row.active ? 'border-l-pos/60' : 'border-l-border-strong')}
            getRowAccent={(row) => (row.fired ? 'var(--tb-neg)' : row.active ? 'var(--tb-pos)' : 'var(--tb-warn)')}
            getRowTierLabel={(row) => triggerTier(row)}
            onRowClick={(row) => openQuickFact(row.symbol)}
            emptyMessage="当前核心标的暂无已配置条件提醒 · 可在上方「新建条件提醒」表单中添加"
          />
        </div>
        </DraggableContextBlock>
      )}
    </div>
  )
}
