import { BellRing, CalendarClock, FileText, Sparkles } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import {
  DataTable,
  type DataTableColumn,
  Section,
  Segmented,
  type SegmentedOption,
  StatusBadge,
  type StatusBadgeTone,
} from '@/components/Primitives'
import { useQuickFact } from '@/components/QuickFactContext'
import { cn } from '@/lib/utils'
import { isNum } from '@/pages/market/marketFormat'
import {
  formatAlertKindLabel,
  formatBucketLabel,
  type RadarWatchlistAlert,
  type RadarWatchlistOverviewItemModel,
} from './radarContracts'

type CenterMode = 'alerts' | 'overview'

const ALERT_PRESETS = [
  { label: '5Y 低估 ≤P20', prompt: '/alert 为我的 Plan/Portfolio 自选标的批量评估并配置「5Y 估值分位 ≤ 20%」低估提醒条件。' },
  { label: '跌破 200DMA', prompt: '/alert 为自选标的评估并配置「价格跌破 200DMA」趋势预警条件。' },
  { label: '财报前 5 天', prompt: '/alert 检查自选标的财报日历，并配置「财报前 5 天」提醒。' },
  { label: '52W 回撤 ≥15%', prompt: '/alert 为自选标的评估并配置「52 周回撤 ≥ 15%」风控提醒。' },
] as const

function severityMeta(severity: string | null | undefined): { tone: StatusBadgeTone; label: string; border: string } {
  const s = (severity ?? '').trim().toLowerCase()
  if (s === 'high' || s === 'critical' || s === 'error') {
    return { tone: 'neg', label: '重点关注', border: 'border-l-rose-400' }
  }
  if (s === 'warn' || s === 'warning' || s === 'medium') {
    return { tone: 'warn', label: '条件触发', border: 'border-l-amber-400' }
  }
  return { tone: 'info', label: '观察提醒', border: 'border-l-sky-400' }
}

function fmtPct(v: number | null | undefined, digits = 1): string {
  if (!isNum(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

function fmtPrice(v: number | null | undefined): string {
  if (!isNum(v)) return '—'
  return v >= 100 ? `$${v.toFixed(1)}` : `$${v.toFixed(2)}`
}

function fmtMultiple(rule: string | null | undefined, val: number | null | undefined): string {
  if (!isNum(val)) return '—'
  const digits = rule === 'PB' || rule === 'EV/Sales' ? 2 : 1
  return `${rule ? `${rule} ` : ''}${val.toFixed(digits)}x`
}

function FiveYearPercentileBar({ pct }: { pct: number | null | undefined }) {
  if (!isNum(pct)) return <span className="text-xs text-muted">—</span>
  const clamped = Math.max(0, Math.min(100, pct))
  const barColor = clamped <= 25 ? 'bg-emerald-400' : clamped >= 80 ? 'bg-rose-400' : 'bg-sky-400'
  return (
    <div className="inline-flex items-center gap-2 tabular-nums">
      <div className="h-1.5 w-14 overflow-hidden rounded-full bg-elevated">
        <div className={cn('h-full rounded-full', barColor)} style={{ width: `${Math.max(6, clamped)}%` }} />
      </div>
      <span className="font-mono text-xs text-secondary">P{Math.round(clamped)}</span>
    </div>
  )
}

/**
 * Layer 3 of the v8.0 Obsidian `/radar` Battle Desk — 「自选作战清单 & 提醒中心」 (replacing the retired `/valuation` tab):
 * - Segmented toggle: `仅看告警 (N)` | `全部自选 Plan / Portfolio (M)`
 * - Overview table backed by `radar.watchlist_overview[]`: price, 1M return, primary multiple + 5Y bar,
 *   earnings countdown, trigger counts, active/pending AI dossier badges.
 * - Clicking ANY ticker opens the Global Ticker Inspector Drawer via `useQuickFact().openQuickFact(symbol)`.
 * - Header `✦ AI 管理提醒` button + 1-click preset pills prefilling Copilot `/alert`.
 */
export function WatchlistSymbolAlertsPanel({
  alerts,
  overview = [],
}: {
  alerts: readonly RadarWatchlistAlert[]
  overview?: readonly RadarWatchlistOverviewItemModel[]
}) {
  const { openQuickFact } = useQuickFact()
  const { openCopilot } = useAiWorkspace()
  const [userMode, setUserMode] = useState<CenterMode | null>(null)
  const [bucketFilter, setBucketFilter] = useState<'all' | string>('all')

  const defaultMode: CenterMode = alerts.length > 0 ? 'alerts' : overview.length > 0 ? 'overview' : 'alerts'
  const activeMode: CenterMode = userMode ?? defaultMode

  const modeOptions: readonly SegmentedOption<CenterMode>[] = [
    { value: 'alerts', label: `仅看告警 (${alerts.length})` },
    { value: 'overview', label: `全部自选 Plan / Portfolio (${overview.length})` },
  ]

  const bucketOptions = useMemo<SegmentedOption<string>[]>(() => {
    const counts = new Map<string, number>()
    const source = activeMode === 'overview' ? overview : alerts
    for (const item of source) {
      const k = (item.list_bucket || 'watch').trim().toLowerCase()
      counts.set(k, (counts.get(k) ?? 0) + 1)
    }
    if (counts.size <= 1) return []
    const opts: SegmentedOption<string>[] = [{ value: 'all', label: `全部 (${source.length})` }]
    for (const [k, n] of counts.entries()) {
      opts.push({ value: k, label: `${formatBucketLabel(k)} (${n})` })
    }
    return opts
  }, [activeMode, alerts, overview])

  const visibleAlerts = useMemo(() => {
    if (bucketFilter === 'all') return alerts
    return alerts.filter((a) => (a.list_bucket || 'watch').trim().toLowerCase() === bucketFilter)
  }, [alerts, bucketFilter])

  const visibleOverview = useMemo(() => {
    if (bucketFilter === 'all') return overview
    return overview.filter((o) => (o.list_bucket || 'watch').trim().toLowerCase() === bucketFilter)
  }, [bucketFilter, overview])

  const overviewColumns = useMemo<readonly DataTableColumn<RadarWatchlistOverviewItemModel>[]>(
    () => [
      {
        id: 'symbol',
        header: '标的 / 分组',
        render: (row) => {
          const sym = row.symbol.trim().toUpperCase()
          return (
            <div className="flex min-w-0 items-center gap-2">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation()
                  openQuickFact(sym)
                }}
                aria-label={`打开 ${sym} 标的速览`}
                className="rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-table font-semibold text-info transition-colors hover:border-sky-400/60 hover:bg-hover"
              >
                {sym}
              </button>
              <div className="min-w-0">
                <div className="max-w-[160px] truncate text-xs font-medium text-primary">{row.name ?? sym}</div>
                <div className="text-xs text-muted">{formatBucketLabel(row.list_bucket)}</div>
              </div>
            </div>
          )
        },
      },
      {
        id: 'price',
        header: '现价 / 1M',
        numeric: true,
        render: (row) => (
          <div className="flex flex-col items-end font-mono">
            <span className="font-semibold text-primary">{fmtPrice(row.price)}</span>
            <span
              className={cn(
                'text-xs',
                !isNum(row.ret_1m_pct) ? 'text-muted' : row.ret_1m_pct >= 0 ? 'text-pos' : 'text-neg',
              )}
            >
              1M {fmtPct(row.ret_1m_pct, 1)}
            </span>
          </div>
        ),
      },
      {
        id: 'multiple',
        header: '主估值倍数 · 5Y 分位',
        align: 'left',
        render: (row) => (
          <div className="flex flex-col gap-1">
            <span className="font-mono text-xs text-primary">
              {fmtMultiple(row.primary_multiple_rule, row.primary_multiple_value)}
            </span>
            <FiveYearPercentileBar pct={row.primary_pct_5y ?? row.pe_pct_5y} />
          </div>
        ),
      },
      {
        id: 'earnings',
        header: '财报倒计时',
        align: 'right',
        render: (row) =>
          row.earnings_countdown_days != null ? (
            <StatusBadge
              tone={
                row.earnings_countdown_days <= 5
                  ? 'neg'
                  : row.earnings_countdown_days <= 14
                    ? 'warn'
                    : 'neutral'
              }
            >
              <CalendarClock className="h-3 w-3" aria-hidden="true" />
              <span>{row.earnings_countdown_days === 0 ? '今日' : `${row.earnings_countdown_days}天`}</span>
            </StatusBadge>
          ) : (
            <span className="text-xs text-muted">—</span>
          ),
      },
      {
        id: 'triggers',
        header: '监控提醒',
        align: 'right',
        render: (row) =>
          row.fired_trigger_count > 0 ? (
            <StatusBadge tone="warn">
              已触发 {row.fired_trigger_count}/{row.active_trigger_count}
            </StatusBadge>
          ) : row.active_trigger_count > 0 ? (
            <StatusBadge tone="neutral">监控中 {row.active_trigger_count}</StatusBadge>
          ) : (
            <span className="text-xs text-muted">未设提醒</span>
          ),
      },
      {
        id: 'dossier',
        header: 'AI 研报',
        align: 'right',
        render: (row) =>
          row.has_pending_dossier ? (
            <StatusBadge tone="violet">
              <Sparkles className="h-3 w-3" aria-hidden="true" />
              <span>待审重估</span>
            </StatusBadge>
          ) : row.has_active_dossier ? (
            <StatusBadge tone="info">
              <FileText className="h-3 w-3" aria-hidden="true" />
              <span>已建档</span>
            </StatusBadge>
          ) : (
            <span className="text-xs text-muted">未建档</span>
          ),
      },
    ],
    [openQuickFact],
  )

  return (
    <Section
      ariaLabel="自选观察池条件提醒"
      title={
        <span className="inline-flex items-center gap-2">
          <BellRing className="h-4 w-4 text-warn" aria-hidden="true" />
          <span>自选作战清单 &amp; 提醒中心</span>
        </span>
      }
      subtitle={
        alerts.length > 0
          ? `触发 ${alerts.length} 项监控条件 · 自选 ${overview.length} 只`
          : `Plan / Portfolio 共 ${overview.length} 只 · 点击任意标的打开全局抽屉`
      }
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <Segmented
            ariaLabel="自选作战清单视角切换"
            size="xs"
            value={activeMode}
            options={modeOptions}
            onChange={(next) => {
              setUserMode(next)
              setBucketFilter('all')
            }}
          />
          {bucketOptions.length > 0 && (
            <Segmented
              ariaLabel="自选池分组筛选"
              size="xs"
              value={bucketFilter}
              options={bucketOptions}
              onChange={setBucketFilter}
            />
          )}
          <button
            type="button"
            onClick={() =>
              openCopilot({
                prompt: '/alert 请查看当前自选观察池与已配置提醒，帮我新增或调整条件提醒。',
              })
            }
            className="inline-flex h-7 items-center gap-1.5 rounded-md border border-accent-violet/35 bg-accent-violet/10 px-2.5 text-xs font-medium text-primary transition-colors hover:border-accent-violet/65 hover:bg-accent-violet/18"
          >
            <span aria-hidden="true" className="text-accent-violet">
              ✦
            </span>
            <span>AI 管理提醒</span>
          </button>
        </div>
      }
      divided={false}
    >
      {/* 1-Click Alert Preset Pills wired to Copilot `/alert` */}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="text-muted">快捷预设：</span>
        {ALERT_PRESETS.map((preset) => (
          <button
            key={preset.label}
            type="button"
            onClick={() => openCopilot({ prompt: preset.prompt })}
            className="rounded-md border border-border bg-surface px-2.5 py-1 text-xs text-secondary transition-colors hover:border-accent-violet/50 hover:bg-hover hover:text-primary"
          >
            + {preset.label}
          </button>
        ))}
      </div>

      {activeMode === 'overview' ? (
        <div className="tb-plate overflow-hidden">
          <DataTable
            ariaLabel="全部自选作战清单表"
            columns={overviewColumns}
            rows={visibleOverview}
            getRowKey={(row) => `${row.list_bucket}-${row.symbol}`}
            onRowClick={(row) => openQuickFact(row.symbol)}
            emptyMessage="自选观察池暂无标的；可点右上角「✦ AI 管理提醒」同步自选清单。"
          />
        </div>
      ) : visibleAlerts.length === 0 ? (
        <div className="tb-plate flex flex-wrap items-center justify-between gap-2 px-4 py-3 text-xs text-secondary">
          <span>自选观察池（Plan / Portfolio）暂无触发条件提醒</span>
          {overview.length > 0 ? (
            <button
              type="button"
              onClick={() => setUserMode('overview')}
              className="font-medium text-info hover:underline"
            >
              查看全部自选 ({overview.length}) →
            </button>
          ) : (
            <button
              type="button"
              onClick={() => openCopilot({ prompt: '/alert 请帮我为观察池配置第一批估值与技术位提醒。' })}
              className="font-medium text-accent-violet hover:underline"
            >
              ✦ 让 AI 配置首批提醒
            </button>
          )}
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
                className={cn(
                  'tb-plate flex flex-col justify-between gap-2.5 border-l-2 p-3.5 text-xs transition-colors hover:border-border-strong',
                  sev.border,
                )}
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
                    <button
                      type="button"
                      onClick={() => openQuickFact(sym)}
                      className="font-medium text-info hover:underline"
                    >
                      标的详情 ↗
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        openCopilot({
                          focusSymbol: sym,
                          prompt: `/alert 请结合 ${sym} 当前告警「${alert.title}」检查估值与技术位，给出提醒调整建议。`,
                        })
                      }
                      className="font-medium text-accent-violet hover:underline"
                    >
                      ✦ AI 核查
                    </button>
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
