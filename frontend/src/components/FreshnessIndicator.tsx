import { Popover } from '@base-ui/react/popover'
import { useQuery } from '@tanstack/react-query'
import { Ban, Check, Clock, HelpCircle, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { statusQuery, statusStaleQuery } from '@/api/queries'
import { useAiWorkspace } from '@/components/AiWorkspaceContext'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { formatGeneratedTime, formatSessionLabel, formatShortDate } from '@/lib/stale'
import { cn } from '@/lib/utils'

const STATE_LABEL: Record<'stale' | 'quarantined' | 'missing', string> = {
  stale: '滞后',
  quarantined: '隔离',
  missing: '缺失',
}

const AUTOMATION_STATUS_LABEL: Record<'ok' | 'degraded' | 'failed' | 'paused' | 'stale', string> = {
  ok: '正常',
  degraded: '降级',
  failed: '失败',
  paused: '暂停',
  stale: '超期',
}

/**
 * Compact header-embedded read-only data freshness ledger + automation heartbeat popover.
 * Strictly neutral desaturated slate ink for market data freshness (zero red/green/amber)
 * so staleness never collides with market direction; semantic theme tokens surface only
 * non-ok background automation failures/degradations/action items.
 */
export function FreshnessIndicator() {
  const [open, setOpen] = useState(false)
  const { openCopilot } = useAiWorkspace()
  const status = useQuery(statusQuery)

  useEscHandler(ESC_PRIORITY.POPOVER, open, () => setOpen(false))

  const freshness = status.data?.freshness
  const liveGeneration = status.data?.generation ?? null
  const staleTruncated = Boolean(freshness?.stale_truncated)
  const fullStale = useQuery({
    ...statusStaleQuery(liveGeneration),
    enabled: open && staleTruncated && liveGeneration !== null,
  })
  const expandedStale =
    staleTruncated && fullStale.data && liveGeneration !== null && fullStale.data.generation === liveGeneration
      ? fullStale.data
      : undefined
  const expectedSession = freshness?.expected_session ?? status.data?.as_of ?? null
  const sessionLabel = formatSessionLabel(expectedSession)
  const shortSession = formatShortDate(expectedSession) ?? expectedSession ?? '—'
  const generatedTime = formatGeneratedTime(status.data?.generated_at)
  const groups = freshness?.groups ?? []
  const previewStaleItems = freshness?.stale ?? []
  const staleItems = expandedStale?.items ?? previewStaleItems
  const staleTotal = expandedStale?.total ?? freshness?.stale_total ?? previewStaleItems.length
  const lateGroups = groups.filter((g) => g.state === 'late')
  const quarantinedGroups = new Set([
    ...groups.filter((g) => g.has_quarantined).map((g) => g.key),
    ...staleItems.filter((it) => it.state === 'quarantined').map((it) => it.group),
  ])
  const automationUnits = status.data?.automation ?? []
  const failedUnits = automationUnits.filter((u) => u.status === 'failed' || u.status === 'stale')
  const degradedUnits = automationUnits.filter((u) => u.status === 'degraded')
  const actionNeededTotal = automationUnits.reduce(
    (sum, u) => sum + (typeof u.action_needed_count === 'number' ? u.action_needed_count : 0),
    0,
  )
  const hasAutoAlert = failedUnits.length > 0 || degradedUnits.length > 0 || actionNeededTotal > 0

  return (
    <Popover.Root
      open={open}
      onOpenChange={(next, details) => {
        if (!next && details?.reason === 'escape-key') return
        setOpen(next)
      }}
    >
      <Popover.Trigger
        type="button"
        aria-label="数据新鲜度账本"
        title={sessionLabel ? `收盘 ${sessionLabel}` : undefined}
        className={cn(
          'inline-flex h-8 min-w-0 max-w-[440px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border px-1.5 text-xs text-secondary tabular-nums transition-colors hover:bg-hover/80 hover:text-primary sm:px-2.5 lg:max-w-none',
          failedUnits.length > 0
            ? 'border-neg/40 bg-neg/10'
            : degradedUnits.length > 0
              ? 'border-warn/40 bg-warn/10'
              : 'border-transparent hover:border-border',
        )}
      >
        {status.isError ? (
          <>
            <HelpCircle className="h-3.5 w-3.5 shrink-0 text-muted" aria-hidden="true" />
            <span>状态未知</span>
          </>
        ) : status.data ? (
          <>
            <span
              aria-hidden="true"
              className={cn(
                'h-2 w-2 shrink-0 rounded-full',
                failedUnits.length > 0
                  ? 'bg-neg'
                  : degradedUnits.length > 0
                    ? 'bg-warn'
                    : lateGroups.length === 0
                      ? 'bg-slate-400'
                      : 'border border-dashed border-slate-500 bg-transparent',
              )}
            />
            <span className={cn('hidden shrink-0', hasAutoAlert ? 'xl:inline' : 'sm:inline')}>
              收盘 {shortSession}
            </span>
            <span aria-hidden="true" className={cn('hidden text-muted', hasAutoAlert ? 'xl:inline' : 'sm:inline')}>
              {' · '}
            </span>
            {lateGroups.length === 0 ? (
              <span className="shrink-0 text-primary">{groups.length > 0 ? '全部最新' : '已同步'}</span>
            ) : (
              <span className="inline-flex shrink-0 items-center gap-1 font-medium text-primary">
                <span>{lateGroups.length} 组滞后</span>
                {quarantinedGroups.size > 0 ? (
                  <Ban className="h-3 w-3 shrink-0 text-muted" aria-hidden="true" />
                ) : (
                  <Clock className="h-3 w-3 shrink-0 text-muted" aria-hidden="true" />
                )}
              </span>
            )}
            {hasAutoAlert && (
              <>
                <span aria-hidden="true" className="text-muted">
                  {' · '}
                </span>
                {failedUnits.length > 0 ? (
                  <span className="shrink-0 font-medium text-neg">后台异常 {failedUnits.length}</span>
                ) : degradedUnits.length > 0 ? (
                  <span className="shrink-0 font-medium text-warn">后台降级 {degradedUnits.length}</span>
                ) : (
                  <span className="shrink-0 font-medium text-info">待处理 {actionNeededTotal}</span>
                )}
              </>
            )}
          </>
        ) : (
          <span className="text-muted">状态读取中…</span>
        )}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="end" sideOffset={8} collisionPadding={16} className="z-40">
          <Popover.Popup
            aria-label="数据新鲜度账本"
            className="w-[min(860px,calc(100vw-2rem))] max-w-[calc(100vw-2rem)] rounded-xl border border-border-strong bg-surface p-4 text-xs text-primary shadow-xl"
          >
            <div className="flex items-start justify-between gap-3 border-b border-border pb-3">
              <div className="space-y-0.5">
                <p className="text-table font-semibold text-primary">数据新鲜度账本</p>
                <p className="text-xs text-secondary tabular-nums">
                  {status.data
                    ? `期望收盘 ${expectedSession ?? '—'}${generatedTime ? ` · ${generatedTime} 生成` : ''} · 快照 #${status.data.generation}`
                    : status.isError
                      ? '无法连接 /api/status'
                      : '读取中…'}
                </p>
              </div>
              <span className="shrink-0 rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-xs text-secondary">
                CLI: tb data status
              </span>
            </div>

            {groups.length > 0 && (
              <div className="mt-3 flex flex-wrap items-center gap-2" aria-label="新鲜度分组汇总">
                {groups.map((g) => {
                  const isLate = g.state === 'late'
                  return (
                    <span
                      key={g.key}
                      className={cn(
                        'inline-flex items-center gap-1 rounded border px-2 py-0.5 text-xs tabular-nums',
                        isLate
                          ? 'border-dashed border-border-strong bg-canvas font-medium text-primary'
                          : 'border-border bg-surface text-secondary',
                      )}
                    >
                      <span>
                        {g.label} {g.fresh}/{g.total}
                      </span>
                      {isLate ? (
                        quarantinedGroups.has(g.key) ? (
                          <Ban className="h-3 w-3 text-muted" aria-hidden="true" />
                        ) : (
                          <Clock className="h-3 w-3 text-muted" aria-hidden="true" />
                        )
                      ) : (
                        <Check className="h-3 w-3 text-muted" aria-hidden="true" />
                      )}
                    </span>
                  )
                })}
              </div>
            )}

            {automationUnits.length > 0 && (
              <section
                aria-label="后台自动化心跳"
                className="mt-3 space-y-2 border-t border-border pt-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <p className="text-table font-semibold text-primary">后台自动化心跳</p>
                    {actionNeededTotal > 0 && (
                      <span className="rounded border border-info/30 bg-info/10 px-1.5 py-0.5 font-mono text-xs text-info tabular-nums">
                        待处理 {actionNeededTotal}
                      </span>
                    )}
                  </div>
                  {(failedUnits.length > 0 || degradedUnits.length > 0) && (
                    <button
                      type="button"
                      data-testid="freshness-diagnose-dsh-btn"
                      onClick={() => {
                        const targetUnits = failedUnits.length > 0 ? failedUnits : degradedUnits
                        const details = targetUnits
                          .map(
                            (u) =>
                              `${u.unit}(状态=${AUTOMATION_STATUS_LABEL[u.status]}, rc=${u.exit_code ?? '未知'}, 错误=${u.error || u.summary || '无'})`,
                          )
                          .join('；')
                        setOpen(false)
                        openCopilot({
                          prompt: `请诊断以下后台自动化任务异常并给出排查建议：${details}`,
                        })
                      }}
                      className="inline-flex h-7 items-center gap-1 rounded-full border border-neg/35 bg-neg/[0.08] px-2.5 text-xs font-medium text-neg transition-colors hover:bg-neg/15"
                    >
                      <Sparkles className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      <span>问 DSH 诊断</span>
                    </button>
                  )}
                </div>
                <div className="max-h-56 overflow-auto rounded-md border border-border bg-surface">
                  <table className="w-full border-collapse text-xs tabular-nums" aria-label="后台任务状态表">
                    <thead className="sticky top-0 bg-elevated text-left text-muted">
                      <tr className="border-b border-border">
                        <th className="px-2.5 py-1.5 font-medium whitespace-nowrap">任务</th>
                        <th className="px-2.5 py-1.5 font-medium whitespace-nowrap">状态</th>
                        <th className="px-2.5 py-1.5 font-medium whitespace-nowrap">最近运行</th>
                        <th className="px-2.5 py-1.5 font-medium">摘要 / 错误</th>
                        <th className="px-2.5 py-1.5 text-right font-medium whitespace-nowrap">待办</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[...automationUnits]
                        .sort((a, b) => {
                          const rank = (s: typeof a.status) =>
                            s === 'failed' || s === 'stale' ? 0 : s === 'degraded' ? 1 : s === 'paused' ? 2 : 3
                          return rank(a.status) - rank(b.status)
                        })
                        .map((u) => {
                          const statusTone =
                            u.status === 'failed' || u.status === 'stale'
                              ? 'border-neg/30 bg-neg/10 text-neg'
                              : u.status === 'degraded'
                                ? 'border-warn/30 bg-warn/10 text-warn'
                                : u.status === 'paused'
                                  ? 'border-border-strong bg-canvas text-muted'
                                  : 'border-border bg-canvas text-secondary'
                          const shortRunDate = formatShortDate(u.last_run_at ? u.last_run_at.slice(0, 10) : null)
                          const runClock = formatGeneratedTime(u.last_run_at)
                          const runLabel =
                            u.age_hours != null && shortRunDate
                              ? `${shortRunDate} (${Math.round(u.age_hours)}h)`
                              : shortRunDate && runClock
                                ? `${shortRunDate} ${runClock}`
                                : runClock ?? u.last_run_at ?? '—'
                          const detail = u.error || u.summary || '—'
                          return (
                            <tr key={u.unit} className="border-b border-border last:border-0 hover:bg-hover/60">
                              <td className="px-2.5 py-1.5 font-mono font-medium text-primary whitespace-nowrap">
                                {u.unit}
                              </td>
                              <td className="px-2.5 py-1.5 whitespace-nowrap">
                                <span className={cn('inline-flex rounded border px-1.5 py-0.5 font-medium', statusTone)}>
                                  {AUTOMATION_STATUS_LABEL[u.status]}
                                </span>
                              </td>
                              <td className="px-2.5 py-1.5 font-mono text-secondary whitespace-nowrap">
                                {runLabel}
                              </td>
                              <td className="min-w-[180px] break-words px-2.5 py-1.5 text-secondary">
                                {detail}
                              </td>
                              <td className="px-2.5 py-1.5 text-right font-mono text-secondary whitespace-nowrap">
                                {u.action_needed_count ?? 0}
                              </td>
                            </tr>
                          )
                        })}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            {staleItems.length > 0 ? (
              <div className="mt-3 max-h-60 overflow-auto rounded-md border border-border bg-surface">
                <table className="w-full border-collapse text-xs tabular-nums" aria-label="异常数据集列表">
                  <thead className="sticky top-0 bg-elevated text-left text-muted">
                    <tr className="border-b border-border">
                      <th className="px-2.5 py-2 font-medium whitespace-nowrap">数据集</th>
                      <th className="px-2.5 py-2 font-medium whitespace-nowrap">来源</th>
                      <th className="px-2.5 py-2 font-medium whitespace-nowrap">截至</th>
                      <th className="px-2.5 py-2 text-right font-medium whitespace-nowrap">滞后 / SLA</th>
                      <th className="px-2.5 py-2 font-medium whitespace-nowrap">状态</th>
                      <th className="px-2.5 py-2 font-medium">最近错误</th>
                    </tr>
                  </thead>
                  <tbody>
                    {staleItems.map((it) => (
                      <tr key={`${it.group}:${it.key}`} className="border-b border-border last:border-0 hover:bg-hover/60">
                        <td className="px-2.5 py-1.5 font-mono font-medium text-primary whitespace-nowrap">{it.key}</td>
                        <td className="px-2.5 py-1.5 text-secondary whitespace-nowrap">{it.source}</td>
                        <td className="px-2.5 py-1.5 font-mono text-secondary whitespace-nowrap">
                          {formatShortDate(it.as_of) ?? '—'}
                        </td>
                        <td className="px-2.5 py-1.5 text-right text-secondary whitespace-nowrap">
                          {it.lag_sessions != null ? `${it.lag_sessions}日` : '—'} / {it.sla_sessions}日
                        </td>
                        <td className="px-2.5 py-1.5 whitespace-nowrap">
                          <span className="inline-flex items-center gap-1 rounded border border-dashed border-border-strong px-1.5 py-0.5 text-muted">
                            {it.state === 'quarantined' ? (
                              <Ban className="h-3 w-3" aria-hidden="true" />
                            ) : (
                              <Clock className="h-3 w-3" aria-hidden="true" />
                            )}
                            <span>{STATE_LABEL[it.state]}</span>
                          </span>
                        </td>
                        <td className="min-w-[180px] break-words px-2.5 py-1.5 text-secondary">
                          {it.last_error ?? '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {staleTruncated && (
                  <p className="border-t border-border bg-canvas px-2.5 py-1.5 text-xs text-muted">
                    {fullStale.isPending
                      ? `正在加载全部 ${staleTotal} 项异常明细…`
                      : expandedStale == null
                        ? `仅展示前 ${previewStaleItems.length} 条异常项（共 ${staleTotal} 项）`
                        : staleTotal > previewStaleItems.length
                          ? `已展开全部 ${staleTotal} 项异常数据集`
                          : null}
                  </p>
                )}
              </div>
            ) : (
              groups.length > 0 && (
                <p className="mt-3 text-xs text-secondary">全部受控数据集均在新鲜度 SLA 内。</p>
              )
            )}

            <div className="mt-3 space-y-1 border-t border-border pt-2.5 text-xs text-muted">
              <p>每 5 分钟只读检查本地 /api/status 快照与账本，后台定时刷新后自动同步缓存。</p>
              <p className="font-mono">CLI: tb data status · 补拉与运维由 Agent / CLI 执行</p>
            </div>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}
