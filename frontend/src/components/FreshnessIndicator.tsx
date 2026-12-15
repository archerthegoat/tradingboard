import { Popover } from '@base-ui/react/popover'
import { useQuery } from '@tanstack/react-query'
import { Ban, Check, Clock, HelpCircle } from 'lucide-react'
import { useState } from 'react'
import { statusQuery, statusStaleQuery } from '@/api/queries'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { formatGeneratedTime, formatSessionLabel, formatShortDate } from '@/lib/stale'
import { cn } from '@/lib/utils'

const STATE_LABEL: Record<'stale' | 'quarantined' | 'missing', string> = {
  stale: '滞后',
  quarantined: '隔离',
  missing: '缺失',
}

/**
 * Compact header-embedded read-only data freshness ledger + popover.
 * Strictly neutral desaturated slate ink (zero red/green/amber) so staleness never collides with market direction.
 */
export function FreshnessIndicator() {
  const [open, setOpen] = useState(false)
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
        className="inline-flex h-8 min-w-0 max-w-[300px] items-center gap-1.5 truncate rounded-md px-2.5 text-xs text-secondary tabular-nums transition-colors hover:bg-hover hover:text-primary"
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
                lateGroups.length === 0 ? 'bg-slate-400' : 'border border-dashed border-slate-400 bg-transparent',
              )}
            />
            <span className="shrink-0">收盘 {sessionLabel ?? expectedSession ?? '—'}</span>
            <span aria-hidden="true" className="text-muted">
              ·
            </span>
            {lateGroups.length === 0 ? (
              <span className="shrink-0 text-primary">{groups.length > 0 ? '全部最新' : '已同步'}</span>
            ) : (
              <span className="inline-flex min-w-0 items-center gap-2 truncate font-medium text-primary">
                {lateGroups.slice(0, 3).map((g) => (
                  <span key={g.key} className="inline-flex shrink-0 items-center gap-1">
                    <span>
                      {g.label} {g.fresh}/{g.total}
                    </span>
                    {quarantinedGroups.has(g.key) ? (
                      <Ban className="h-3 w-3 shrink-0 text-muted" aria-hidden="true" />
                    ) : (
                      <Clock className="h-3 w-3 shrink-0 text-muted" aria-hidden="true" />
                    )}
                  </span>
                ))}
                {lateGroups.length > 3 && <span className="shrink-0">+{lateGroups.length - 3}组</span>}
              </span>
            )}
          </>
        ) : (
          <span className="text-muted">状态读取中…</span>
        )}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="end" sideOffset={8} className="z-40">
          <Popover.Popup
            aria-label="数据新鲜度账本"
            className="w-[580px] max-w-[92vw] rounded-lg border border-border-strong bg-elevated p-4 text-xs text-primary shadow-2xl"
          >
            <div className="flex items-start justify-between gap-3 border-b border-border pb-3">
              <div className="space-y-0.5">
                <p className="text-table font-semibold text-primary">数据新鲜度账本</p>
                <p className="text-xs text-secondary tabular-nums">
                  {status.data
                    ? `期望收盘 ${expectedSession ?? '—'}${generatedTime ? ` · ${generatedTime} 生成` : ''} · 世代 #${status.data.generation}`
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
                      <span>{g.label}</span>
                      <span>
                        {g.fresh}/{g.total}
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

            {staleItems.length > 0 ? (
              <div className="mt-3 max-h-60 overflow-auto rounded-md border border-border bg-surface">
                <table className="w-full border-collapse text-xs tabular-nums" aria-label="异常数据集列表">
                  <thead className="sticky top-0 bg-canvas text-left text-secondary">
                    <tr className="border-b border-border">
                      <th className="px-2.5 py-2 font-medium">数据集</th>
                      <th className="px-2.5 py-2 font-medium">来源</th>
                      <th className="px-2.5 py-2 font-medium">截至</th>
                      <th className="px-2.5 py-2 text-right font-medium">滞后 / SLA</th>
                      <th className="px-2.5 py-2 font-medium">状态</th>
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
                        <td
                          className="max-w-[180px] truncate px-2.5 py-1.5 text-muted"
                          title={it.last_error ?? undefined}
                        >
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
              <p>每 5 分钟只读检查本地 /api/status 世代与账本，后台定时刷新后自动同步缓存。</p>
              <p className="font-mono">CLI: tb data status · 补拉与运维由 Agent / CLI 执行</p>
            </div>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}
