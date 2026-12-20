import { BellRing, CalendarClock, Eye, FileText, Newspaper, SlidersHorizontal } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { DataTable, type DataTableColumn, SortHeader, StatusBadge } from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import {
  formatTriggerRule,
  type PortfolioRowTier,
  type PortfolioTriggerRow,
  type PortfolioWorkbenchRow,
} from './portfolioData'

type SortKey = 'priority' | 'symbol' | 'weight' | 'ret1d' | 'ret1m' | 'valuation'
type SortDir = 'asc' | 'desc'

const TIER_RANK: Record<PortfolioRowTier, number> = { red: 0, yellow: 1, green: 2 }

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
  return `${rule ? `${rule} ` : ''}${val.toFixed(digits)}x`
}

function tierDotClass(tier: PortfolioRowTier): string {
  if (tier === 'red') return 'bg-neg'
  if (tier === 'yellow') return 'bg-warn'
  return 'bg-pos'
}

function FiveYearPercentileBar({ pct }: { pct: number }) {
  const clamped = Math.max(0, Math.min(100, pct))
  const barColor = clamped <= 25 ? 'bg-emerald-400' : clamped >= 80 ? 'bg-rose-400' : 'bg-sky-400'
  return (
    <div className="inline-flex items-center gap-2 tabular-nums">
      <div className="h-1.5 w-14 overflow-hidden rounded-full bg-white/10">
        <div className={cn('h-full rounded-full', barColor)} style={{ width: `${Math.max(6, clamped)}%` }} />
      </div>
      <span className="font-mono text-xs text-secondary">P{Math.round(clamped)}</span>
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
 * Dense Sortable Stock + ETF Table for `/portfolio` (`当前持仓` & `待买计划 Plan`):
 * - Calm green holdings are ALWAYS visible by default (never hidden behind a collapsed toggle).
 * - Default sort pins Red/Yellow alerts at top, followed by weight desc / symbol asc.
 * - Full row clickable to open `标的检视` (`useQuickFact().openQuickFact`).
 */
export function PortfolioInstrumentTable({
  rows,
  mode,
  emptyMessage,
}: {
  rows: readonly PortfolioWorkbenchRow[]
  mode: 'holdings' | 'plan'
  emptyMessage: string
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
        return (
          TIER_RANK[a.tier] - TIER_RANK[b.tier] ||
          (b.weight_pct ?? -1) - (a.weight_pct ?? -1) ||
          a.symbol.localeCompare(b.symbol)
        )
      }
      if (sortKey === 'symbol') {
        const cmp = a.symbol.localeCompare(b.symbol)
        return sortDir === 'asc' ? cmp : -cmp
      }
      if (sortKey === 'weight') {
        return compareNullableNum(a.weight_pct, b.weight_pct, sortDir) || a.symbol.localeCompare(b.symbol)
      }
      if (sortKey === 'ret1d') {
        return compareNullableNum(a.ret_1d_pct, b.ret_1d_pct, sortDir) || a.symbol.localeCompare(b.symbol)
      }
      if (sortKey === 'ret1m') {
        return compareNullableNum(a.ret_1m_pct, b.ret_1m_pct, sortDir) || a.symbol.localeCompare(b.symbol)
      }
      // valuation / technicals: use 5Y pct when available, else ma200_dist_pct
      const aMetric = a.primary_pct_5y ?? a.ma200_dist_pct
      const bMetric = b.primary_pct_5y ?? b.ma200_dist_pct
      return compareNullableNum(aMetric, bMetric, sortDir) || a.symbol.localeCompare(b.symbol)
    })
    return copy
  }, [rows, sortDir, sortKey])

  const columns = useMemo<readonly DataTableColumn<PortfolioWorkbenchRow>[]>(() => {
    const cols: DataTableColumn<PortfolioWorkbenchRow>[] = [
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
          <div className="flex min-w-0 items-center gap-2.5" data-row-tier={row.tier}>
            <span
              aria-label={row.tier === 'red' ? '红灯异常' : row.tier === 'yellow' ? '黄灯关注' : '平稳'}
              className={cn('h-2 w-2 shrink-0 rounded-full', tierDotClass(row.tier))}
            />
            <span className="rounded-full border border-white/14 bg-white/[0.06] px-2.5 py-0.5 font-mono text-table font-semibold text-info">
              {row.symbol}
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="max-w-[170px] truncate text-xs font-medium text-primary">
                  {row.name ?? row.symbol}
                </span>
                <StatusBadge tone={row.bucket === 'portfolio' ? 'info' : 'neutral'}>
                  {row.bucket === 'portfolio' ? '持仓' : '计划'}
                </StatusBadge>
                {row.kind === 'etf' && <StatusBadge tone="violet">ETF</StatusBadge>}
              </div>
              {row.sector && <div className="text-xs text-muted">{row.sector}</div>}
            </div>
          </div>
        ),
      },
    ]

    if (mode === 'holdings') {
      cols.push({
        id: 'weight',
        header: (
          <SortHeader
            label="占比%"
            align="right"
            active={sortKey === 'weight'}
            direction={sortDir}
            onClick={() => toggleSort('weight')}
          />
        ),
        numeric: true,
        render: (row) =>
          row.weight_pct != null ? (
            <div className="flex flex-col items-end gap-1" data-testid={`portfolio-weight-${row.symbol}`}>
              <span className="font-mono text-table font-semibold text-primary">
                {row.weight_pct.toFixed(1)}%
              </span>
              <div className="h-1 w-14 overflow-hidden rounded-full bg-white/10">
                <div
                  className="h-full rounded-full bg-sky-400/80"
                  style={{ width: `${Math.max(5, Math.min(100, row.weight_pct * 2.5))}%` }}
                />
              </div>
            </div>
          ) : (
            <span className="font-mono text-xs text-muted">未填权重</span>
          ),
      })
    }

    cols.push(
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
          <div className="flex flex-col items-end font-mono tabular-nums">
            <span className="font-semibold text-primary">{fmtPrice(row.price)}</span>
            <div className="flex items-center gap-2 text-xs">
              <span
                className={cn(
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
                  !isNum(row.ret_1m_pct)
                    ? 'text-muted'
                    : row.ret_1m_pct >= 0
                      ? 'text-pos'
                      : 'text-neg',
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
            label="5Y分位 / 200DMA"
            align="left"
            active={sortKey === 'valuation'}
            direction={sortDir}
            onClick={() => toggleSort('valuation')}
          />
        ),
        align: 'left',
        render: (row) => {
          const has5y = isNum(row.primary_pct_5y)
          const hasTech = isNum(row.ma200_dist_pct) || isNum(row.dd_52w_pct)
          if (row.kind !== 'etf' && has5y) {
            return (
              <div className="flex flex-col gap-1">
                <span className="font-mono text-xs text-primary">
                  {fmtMultiple(row.primary_multiple_rule, row.primary_multiple_value)}
                </span>
                <FiveYearPercentileBar pct={row.primary_pct_5y!} />
              </div>
            )
          }
          if (hasTech) {
            return (
              <div className="flex flex-col gap-0.5 font-mono text-xs tabular-nums">
                <span
                  className={cn(
                    !isNum(row.ma200_dist_pct)
                      ? 'text-muted'
                      : row.ma200_dist_pct >= 0
                        ? 'text-pos'
                        : 'text-neg',
                  )}
                >
                  200DMA {fmtSignedPct(row.ma200_dist_pct, 1)}
                </span>
                {isNum(row.dd_52w_pct) && (
                  <span className="text-muted">52W回撤 {row.dd_52w_pct.toFixed(1)}%</span>
                )}
              </div>
            )
          }
          return <span className="font-mono text-xs text-muted">数据待同步</span>
        },
      },
      {
        id: 'signals',
        header: '触发 / 财报 / 研报信号',
        align: 'left',
        render: (row) => (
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
            {row.earnings_countdown_days != null && row.earnings_countdown_days <= 14 && (
              <StatusBadge tone={row.earnings_countdown_days <= 5 ? 'neg' : 'warn'}>
                <CalendarClock className="h-3 w-3" aria-hidden="true" />
                <span>财报 {row.earnings_countdown_days === 0 ? '今日' : `${row.earnings_countdown_days}天`}</span>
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
            {row.catalysts.length > 0 && (
              <span
                title={row.catalysts[0]!.title}
                className="inline-flex max-w-[200px] items-center gap-1 truncate text-secondary"
              >
                <Newspaper className="h-3 w-3 shrink-0 text-info" aria-hidden="true" />
                <span className="truncate">{row.catalysts[0]!.title}</span>
              </span>
            )}
            {row.fired_trigger_count === 0 &&
              row.active_trigger_count === 0 &&
              (row.earnings_countdown_days == null || row.earnings_countdown_days > 14) &&
              !row.has_pending_dossier &&
              !row.has_active_dossier &&
              row.catalysts.length === 0 && <span className="text-muted">平稳</span>}
          </div>
        ),
      },
    )

    return cols
  }, [mode, sortDir, sortKey, toggleSort])

  return (
    <div className="tb-plate overflow-hidden">
      <DataTable
        ariaLabel={mode === 'holdings' ? '当前持仓列表' : '待买计划列表'}
        columns={columns}
        rows={sortedRows}
        getRowKey={(row) => `${row.bucket}-${row.symbol}`}
        onRowClick={(row) => openQuickFact(row.symbol)}
        emptyMessage={emptyMessage}
      />
    </div>
  )
}

const TRIGGER_PRESET_ACTIONS = [
  {
    label: '新增 5Y 低估提醒',
    prompt: '/alert 请为核心持仓与待买计划标的评估并配置「5Y 估值分位 ≤ 20%」低估监控提醒。',
  },
  {
    label: '新增 200DMA 预警',
    prompt: '/alert 请为核心持仓与待买计划标的评估并配置「价格跌破 200DMA」趋势预警条件。',
  },
  {
    label: '新增财报前提醒',
    prompt: '/alert 请检查核心标的财报日历，并配置「财报前 5 天」提醒条件。',
  },
] as const

/**
 * Clean Trigger Management Table for `/portfolio` (`触发器管理 (K)`):
 * - Displays configured triggers across core tickers with clear status & symbol-scoped Copilot quick-add/edit.
 * - ZERO mysterious unlabeled `+` buttons!
 */
export function PortfolioTriggersTable({
  triggers,
  isPending,
}: {
  triggers: readonly PortfolioTriggerRow[]
  isPending: boolean
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()

  const columns = useMemo<readonly DataTableColumn<PortfolioTriggerRow>[]>(
    () => [
      {
        id: 'symbol',
        header: '标的 & 分组',
        render: (row) => (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => openQuickFact(row.symbol)}
              aria-label={`打开 ${row.symbol} 标的检视`}
              className="rounded-full border border-white/14 bg-white/[0.06] px-2.5 py-0.5 font-mono text-table font-semibold text-info hover:border-white/24"
            >
              {row.symbol}
            </button>
            {row.bucket && (
              <StatusBadge tone={row.bucket === 'portfolio' ? 'info' : 'neutral'}>
                {row.bucket === 'portfolio' ? '持仓' : '计划'}
              </StatusBadge>
            )}
            {row.name && <span className="max-w-[140px] truncate text-xs text-secondary">{row.name}</span>}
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
          <span className="block max-w-[260px] truncate text-xs text-secondary" title={row.note}>
            {row.note || '—'}
          </span>
        ),
      },
      {
        id: 'actions',
        header: '操作',
        align: 'right',
        render: (row) => (
          <div className="inline-flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={() => openQuickFact(row.symbol)}
              className="inline-flex h-7 items-center gap-1 rounded-full border border-white/12 bg-white/[0.04] px-2.5 text-xs font-medium text-secondary transition-colors hover:border-white/22 hover:text-primary"
            >
              <Eye className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>标的检视</span>
            </button>
            <button
              type="button"
              onClick={() =>
                openCopilot({
                  focusSymbol: row.symbol,
                  prompt: `/alert 请帮我调整或更新 ${row.symbol} 的监控条件 #${row.id}（当前：${formatTriggerRule(row.metric, row.op, row.value)}）。`,
                })
              }
              className="inline-flex h-7 items-center gap-1 rounded-full border border-white/14 bg-white/[0.05] px-2.5 text-xs font-medium text-primary transition-colors hover:border-white/24 hover:bg-white/[0.10]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-info" aria-hidden="true" />
              <span>AI 编辑</span>
            </button>
          </div>
        ),
      },
    ],
    [openCopilot, openQuickFact],
  )

  return (
    <div className="flex flex-col gap-3">
      {/* Clear Labeled Action Bar (NO mysterious unlabeled `+` buttons!) */}
      <div className="tb-plate flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-secondary">快捷新增提醒：</span>
          {TRIGGER_PRESET_ACTIONS.map((preset) => (
            <button
              key={preset.label}
              type="button"
              onClick={() => openCopilot({ prompt: preset.prompt })}
              className="rounded-full border border-white/14 bg-white/[0.05] px-3 py-1 text-xs font-medium text-primary transition-colors hover:border-white/24 hover:bg-white/[0.10] hover:text-info"
            >
              {preset.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={() =>
            openCopilot({
              prompt: '/alert 请基于我的当前持仓与待买计划，为我新增或批量管理监控条件提醒。',
            })
          }
          className="inline-flex h-7 items-center gap-1.5 rounded-full border border-white/14 bg-white/[0.06] px-3 text-xs font-medium text-info transition-colors hover:border-white/24 hover:bg-white/[0.12]"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
          <span>AI 配置条件提醒</span>
        </button>
      </div>

      {isPending && triggers.length === 0 ? (
        <div className="tb-plate h-28 animate-pulse" />
      ) : (
        <div className="tb-plate overflow-hidden">
          <DataTable
            ariaLabel="核心标的触发器管理表"
            columns={columns}
            rows={triggers}
            getRowKey={(row) => `${row.id}-${row.symbol}`}
            emptyMessage="当前核心标的暂无已配置条件提醒 · 点击上方快捷按钮通过 AI 助手配置"
          />
        </div>
      )}
    </div>
  )
}
