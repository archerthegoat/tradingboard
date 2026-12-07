import { Popover } from '@base-ui/react/popover'
import { useQuery } from '@tanstack/react-query'
import { Ban, Check, Clock, HelpCircle, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { statusQuery, statusStaleQuery, useRefreshData } from '@/api/queries'
import { Button } from '@/components/ui/button'
import { ESC_PRIORITY, useEscHandler } from '@/lib/hotkeysStore'
import { formatGeneratedTime, formatSessionLabel, formatShortDate } from '@/lib/stale'
import { cn } from '@/lib/utils'
import { useWarmCacheStatus } from '@/lib/warmCache'

const STATE_LABEL: Record<'stale' | 'quarantined' | 'missing', string> = {
  stale: '滞后',
  quarantined: '隔离',
  missing: '缺失',
}

/**
 * Header-embedded data freshness ledger + popover with the on-demand refresh action (Tier-2).
 * Uses strictly neutral ink/icons (zero red/green/amber) so staleness is never confused with direction.
 */
export function FreshnessIndicator() {
  const [open, setOpen] = useState(false)
  const status = useQuery(statusQuery)
  const refresh = useRefreshData()
  const warmCache = useWarmCacheStatus()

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

  const results = refresh.data?.results ?? []
  const failed = results.filter((r) => r.status === 'failed')
  const added = results.reduce((sum, r) => sum + r.new_bars, 0)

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
        aria-label="数据新鲜度与更新"
        className="inline-flex max-w-[460px] items-center gap-1.5 truncate rounded px-2 py-1 text-xs text-muted-foreground tabular-nums hover:bg-neutral-100 hover:text-foreground"
      >
        {status.isError ? (
          <>
            <HelpCircle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>状态未知</span>
          </>
        ) : status.data ? (
          <>
            <span className="shrink-0">收盘 {sessionLabel ?? expectedSession ?? '—'}</span>
            {generatedTime && lateGroups.length === 0 && (
              <>
                <span aria-hidden="true">·</span>
                <span className="shrink-0">{generatedTime} 生成</span>
              </>
            )}
            <span aria-hidden="true">·</span>
            {lateGroups.length === 0 ? (
              <span className="inline-flex shrink-0 items-center gap-0.5">
                <Check className="h-3 w-3 shrink-0" aria-hidden="true" />
                <span>{groups.length > 0 ? '全部最新' : '已同步'}</span>
              </span>
            ) : (
              <span className="inline-flex min-w-0 items-center gap-2 truncate font-medium text-foreground">
                {lateGroups.slice(0, 3).map((g) => {
                  const hasQuarantine = quarantinedGroups.has(g.key)
                  return (
                    <span key={g.key} className="inline-flex shrink-0 items-center gap-0.5">
                      <span>
                        {g.label} {g.fresh}/{g.total}
                      </span>
                      {hasQuarantine ? (
                        <Ban className="h-3 w-3 shrink-0" aria-hidden="true" />
                      ) : (
                        <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                      )}
                    </span>
                  )
                })}
                {lateGroups.length > 3 && <span className="shrink-0">+{lateGroups.length - 3}组</span>}
              </span>
            )}
          </>
        ) : warmCache.restored && !warmCache.verified ? (
          <span>缓存 · 校验中…</span>
        ) : (
          <span>状态读取中…</span>
        )}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner side="bottom" align="end" sideOffset={6} className="z-40">
          <Popover.Popup
            aria-label="数据新鲜度账本"
            className="w-[560px] max-w-[92vw] rounded-lg border bg-background p-3 text-xs shadow-lg"
          >
            <div className="flex items-center justify-between gap-2 border-b pb-2">
              <div>
                <p className="font-medium text-foreground">数据新鲜度账本</p>
                <p className="text-[11px] text-muted-foreground tabular-nums">
                  {status.data
                    ? `期望收盘 ${expectedSession ?? '—'}${generatedTime ? ` · ${generatedTime} 生成` : ''} · 世代 #${status.data.generation}`
                    : status.isError
                      ? '无法连接 /api/status'
                      : '读取中…'}
                </p>
              </div>
              <Button
                size="sm"
                variant="outline"
                disabled={refresh.isPending}
                onClick={() => refresh.mutate()}
                className="h-7 gap-1 px-2.5 text-xs"
              >
                <RefreshCw className={refresh.isPending ? 'h-3 w-3 animate-spin' : 'h-3 w-3'} aria-hidden="true" />
                {refresh.isPending ? '补拉中…' : '立即补拉'}
              </Button>
            </div>

            {groups.length > 0 && (
              <div className="mt-2 flex flex-wrap items-center gap-1.5" aria-label="新鲜度分组汇总">
                {groups.map((g) => {
                  const isLate = g.state === 'late'
                  const hasQuarantine = quarantinedGroups.has(g.key)
                  return (
                    <span
                      key={g.key}
                      className={cn(
                        'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] tabular-nums',
                        isLate
                          ? 'border-dashed border-neutral-400 font-medium text-foreground'
                          : 'border-neutral-200 text-muted-foreground',
                      )}
                    >
                      <span>{g.label}</span>
                      <span>
                        {g.fresh}/{g.total}
                      </span>
                      {isLate ? (
                        hasQuarantine ? (
                          <Ban className="h-2.5 w-2.5" aria-hidden="true" />
                        ) : (
                          <Clock className="h-2.5 w-2.5" aria-hidden="true" />
                        )
                      ) : (
                        <Check className="h-2.5 w-2.5" aria-hidden="true" />
                      )}
                    </span>
                  )
                })}
              </div>
            )}

            {staleItems.length > 0 ? (
              <div className="mt-2 max-h-56 overflow-auto rounded border">
                <table className="w-full border-collapse text-[11px] tabular-nums" aria-label="异常数据集列表">
                  <thead className="sticky top-0 bg-neutral-50 text-left text-muted-foreground">
                    <tr className="border-b">
                      <th className="px-2 py-1 font-normal">数据集</th>
                      <th className="px-2 py-1 font-normal">来源</th>
                      <th className="px-2 py-1 font-normal">截至</th>
                      <th className="px-2 py-1 text-right font-normal">滞后 / SLA</th>
                      <th className="px-2 py-1 font-normal">状态</th>
                      <th className="px-2 py-1 font-normal">最近错误</th>
                    </tr>
                  </thead>
                  <tbody>
                    {staleItems.map((it) => (
                      <tr key={`${it.group}:${it.key}`} className="border-b last:border-0">
                        <td className="px-2 py-1 font-medium text-foreground whitespace-nowrap">{it.key}</td>
                        <td className="px-2 py-1 text-muted-foreground whitespace-nowrap">{it.source}</td>
                        <td className="px-2 py-1 text-muted-foreground whitespace-nowrap">
                          {formatShortDate(it.as_of) ?? '—'}
                        </td>
                        <td className="px-2 py-1 text-right text-muted-foreground whitespace-nowrap">
                          {it.lag_sessions != null ? `${it.lag_sessions}日` : '—'} / {it.sla_sessions}日
                        </td>
                        <td className="px-2 py-1 whitespace-nowrap">
                          <span className="inline-flex items-center gap-0.5 rounded border border-dashed border-neutral-300 px-1 py-0 text-neutral-500">
                            {it.state === 'quarantined' ? (
                              <Ban className="h-2.5 w-2.5" aria-hidden="true" />
                            ) : (
                              <Clock className="h-2.5 w-2.5" aria-hidden="true" />
                            )}
                            <span>{STATE_LABEL[it.state]}</span>
                          </span>
                        </td>
                        <td
                          className="max-w-[180px] truncate px-2 py-1 text-muted-foreground"
                          title={it.last_error ?? undefined}
                        >
                          {it.last_error ?? '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {staleTruncated && fullStale.isPending && (
                  <p className="border-t bg-neutral-50 px-2 py-1 text-[11px] text-muted-foreground">
                    正在加载全部 {staleTotal} 项异常明细…
                  </p>
                )}
                {staleTruncated && !fullStale.isPending && expandedStale == null && (
                  <p className="border-t bg-neutral-50 px-2 py-1 text-[11px] text-muted-foreground">
                    仅展示前 {previewStaleItems.length} 条异常项（共 {staleTotal} 项）
                  </p>
                )}
                {staleTruncated && expandedStale != null && staleTotal > previewStaleItems.length && (
                  <p className="border-t bg-neutral-50 px-2 py-1 text-[11px] text-muted-foreground">
                    已展开全部 {staleTotal} 项异常数据集
                  </p>
                )}
              </div>
            ) : (
              groups.length > 0 && (
                <p className="mt-2 text-[11px] text-muted-foreground">全部受控数据集均在新鲜度 SLA 内。</p>
              )
            )}

            <div className="mt-2 space-y-1 border-t pt-2 text-[11px] text-muted-foreground">
              <p>每 5 分钟检查本地 /api/status 世代与账本，后台定时刷新后自动同步缓存。</p>
              {refresh.isError && <p className="text-red-600">{refresh.error.message}</p>}
              {refresh.isSuccess && (
                <p className="text-foreground">
                  已检查 {results.length} 个，新增 {added} 根日线
                  {failed.length > 0 && (
                    <span className="text-red-600">
                      ，{failed.length} 个失败：{failed.map((r) => r.symbol).join('、')}
                    </span>
                  )}
                </p>
              )}
            </div>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  )
}
